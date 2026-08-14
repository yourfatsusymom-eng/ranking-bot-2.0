import os
import asyncio
from datetime import datetime, timezone, timedelta

import discord
from discord import app_commands
from discord.ext import commands, tasks
from dotenv import load_dotenv

from database import Database
from config import (
    CHALLENGE_HOURS, RESULT_HOURS, NORMAL_RANKUP_HOURS, TOP3_RANKUP_DAYS,
    INACTIVITY_DAYS, MAX_STREAK, STREAK_START
)
from ranking import RankingManager

load_dotenv()
TOKEN = os.getenv("DISCORD_TOKEN")
GUILD_ID = int(os.getenv("GUILD_ID", "0") or 0)
DB_PATH = os.getenv("DB_PATH", "ranking.db")

if not TOKEN:
    raise RuntimeError("DISCORD_TOKEN is missing from .env")

intents = discord.Intents.default()
intents.members = True
intents.message_content = True

class RankingBot(commands.Bot):
    def __init__(self):
        super().__init__(command_prefix="!", intents=intents)
        self.db = Database(DB_PATH)
        self.ranking = RankingManager(self.db)

    async def setup_hook(self):
        self.ranking.recover_expired_duels()
        if GUILD_ID:
            guild = discord.Object(id=GUILD_ID)
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
        else:
            await self.tree.sync()
        self.timer_loop.start()

    async def close(self):
        self.timer_loop.cancel()
        self.db.close()
        await super().close()

    @tasks.loop(seconds=30)
    async def timer_loop(self):
        expired = self.ranking.process_expired()
        for item in expired:
            channel_id = item.get("channel_id")
            if not channel_id:
                continue
            channel = self.get_channel(channel_id)
            if not channel:
                continue
            await channel.send(item["message"])

    @timer_loop.before_loop
    async def before_timer_loop(self):
        await self.wait_until_ready()

bot = RankingBot()

def admin_only():
    async def predicate(interaction: discord.Interaction):
        return interaction.user.guild_permissions.manage_guild
    return app_commands.check(predicate)

@bot.tree.command(name="rank_join", description="Join the ranking.")
async def rank_join(interaction: discord.Interaction):
    result = bot.ranking.join(interaction.guild_id, interaction.user.id, interaction.user.display_name)
    await interaction.response.send_message(result, ephemeral=True)

@bot.tree.command(name="rank_leave", description="Leave the ranking.")
async def rank_leave(interaction: discord.Interaction):
    result = bot.ranking.leave(interaction.guild_id, interaction.user.id)
    await interaction.response.send_message(result, ephemeral=True)

@bot.tree.command(name="rank", description="Show your ranking profile.")
async def rank(interaction: discord.Interaction):
    p = bot.ranking.profile(interaction.guild_id, interaction.user.id)
    if not p:
        await interaction.response.send_message("You are not in the ranking. Use `/rank_join`.", ephemeral=True)
        return
    await interaction.response.send_message(embed=bot.ranking.profile_embed(p))

@bot.tree.command(name="profile", description="Show another player's profile.")
@app_commands.describe(user="Player to inspect")
async def profile(interaction: discord.Interaction, user: discord.Member):
    p = bot.ranking.profile(interaction.guild_id, user.id)
    if not p:
        await interaction.response.send_message("That player is not in the ranking.", ephemeral=True)
        return
    await interaction.response.send_message(embed=bot.ranking.profile_embed(p))

@bot.tree.command(name="ranking", description="Show the current leaderboard.")
async def leaderboard(interaction: discord.Interaction):
    rows = bot.ranking.leaderboard(interaction.guild_id)
    if not rows:
        await interaction.response.send_message("The ranking is empty.")
        return
    lines = []
    for p in rows[:123]:
        medal = {1:"🥇", 2:"🥈", 3:"🥉"}.get(p["rank"], "")
        streak = f" 🔥{p['streak']}" if p["streak"] >= STREAK_START else ""
        lines.append(f"{medal} **#{p['rank']}** — <@{p['user_id']}>{streak}")
    embed = discord.Embed(title="🏆 Server Ranking", description="\n".join(lines))
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="challenge", description="Challenge an eligible player.")
@app_commands.describe(user="Player you want to challenge")
async def challenge(interaction: discord.Interaction, user: discord.Member):
    if user.id == interaction.user.id:
        await interaction.response.send_message("You cannot challenge yourself.", ephemeral=True)
        return
    result = bot.ranking.create_challenge(interaction.guild_id, interaction.user.id, user.id, interaction.channel_id)
    if isinstance(result, str):
        await interaction.response.send_message(result, ephemeral=True)
        return

    duel_id = result["duel_id"]
    embed = discord.Embed(
        title="⚔️ DUEL CHALLENGE",
        description=f"<@{interaction.user.id}> has challenged <@{user.id}>!",
    )
    embed.add_field(name="Response deadline", value=f"<t:{int(result['deadline'].timestamp())}:R>")
    embed.add_field(name="Ranks", value=f"<@{interaction.user.id}> #{result['challenger_rank']} → <@{user.id}> #{result['target_rank']}")
    await interaction.response.send_message(
        content=f"<@{user.id}>",
        embed=embed,
        view=ChallengeView(bot, duel_id, user.id)
    )

@bot.tree.command(name="result", description="Submit the result of your accepted duel.")
@app_commands.describe(winner="The player who won the duel")
async def result(interaction: discord.Interaction, winner: discord.Member):
    outcome = bot.ranking.submit_result(interaction.guild_id, interaction.user.id, winner.id, interaction.channel_id)
    if isinstance(outcome, str):
        await interaction.response.send_message(outcome, ephemeral=True)
        return
    embed = discord.Embed(
        title="📋 Result Submitted",
        description=f"<@{outcome['winner_id']}> was reported as the winner.\n"
                    f"<@{outcome['loser_id']}> must confirm or dispute the result."
    )
    await interaction.response.send_message(embed=embed, view=ResultView(bot, outcome["duel_id"], outcome["loser_id"]))

@bot.tree.command(name="duels", description="Show your active and recent duels.")
async def duels(interaction: discord.Interaction):
    rows = bot.ranking.duels(interaction.guild_id, interaction.user.id)
    if not rows:
        await interaction.response.send_message("No duels found.", ephemeral=True)
        return
    lines = []
    for d in rows[:15]:
        lines.append(f"#{d['id']} — <@{d['challenger_id']}> vs <@{d['challenged_id']}> — **{d['status']}**")
    await interaction.response.send_message(embed=discord.Embed(title="⚔️ Your Duels", description="\n".join(lines)), ephemeral=True)

@bot.tree.command(name="streak", description="Show your current streak.")
async def streak(interaction: discord.Interaction):
    p = bot.ranking.profile(interaction.guild_id, interaction.user.id)
    if not p:
        await interaction.response.send_message("You are not ranked.", ephemeral=True)
        return
    await interaction.response.send_message(
        f"🔥 Your current streak is **{p['streak']}**. Maximum streak: **{MAX_STREAK}**.",
        ephemeral=True
    )

@bot.tree.command(name="history", description="Show your recent duel history.")
async def history(interaction: discord.Interaction):
    rows = bot.ranking.history(interaction.guild_id, interaction.user.id)
    if not rows:
        await interaction.response.send_message("No history yet.", ephemeral=True)
        return
    text = "\n".join(
        f"<@{r['opponent_id']}> — {'WIN' if r['won'] else 'LOSS'} — {r['created_at']}"
        for r in rows[:20]
    )
    await interaction.response.send_message(embed=discord.Embed(title="📜 Duel History", description=text), ephemeral=True)

@bot.tree.command(name="rules", description="Show the ranking rules.")
async def rules(interaction: discord.Interaction):
    text = (
        "**1.** Join/leave with `/rank_join` and `/rank_leave`.\n"
        "**2.** Normally challenge the player directly above you.\n"
        "**3.** A challenge has 72 hours to be accepted.\n"
        "**4.** No response within 72 hours = challenger takes the target's rank.\n"
        "**5.** After acceptance, the result must be submitted and confirmed within 10 hours.\n"
        "**6.** Unconfirmed expiry rolls the temporary rank state back.\n"
        "**7.** Streaks start at 5 consecutive wins, max 20, and reset on a loss.\n"
        "**8.** A streak allows challenging the player directly above or the player N ranks above, where N is the streak.\n"
        "**9.** Top 3 rank-ups have a 7-day cooldown; otherwise one rank-up per 24 hours.\n"
        "**10.** Excessive stalling/parry camping is illegal.\n"
        "**11.** The winner may decline an immediate rematch without giving a reason.\n"
        "**12.** Inactive players can be skipped after the configured inactivity period.\n"
        "**13.** 🥇🥈🥉 are shown in the names of ranks 1–3; streak flames are shown in names for active streaks.\n"
        "**💀 Skill Issue Rule:** no blaming lag, keyboard, mouse, map, internet, opponent, or the planets."
    )
    await interaction.response.send_message(embed=discord.Embed(title="📜 Ranking Rules", description=text))

@bot.tree.command(name="admin_rank", description="Admin: set a player's rank.")
@app_commands.describe(user="Player", rank="New rank")
@app_commands.checks.has_permissions(manage_guild=True)
async def admin_rank(interaction: discord.Interaction, user: discord.Member, rank: int):
    await interaction.response.send_message(bot.ranking.admin_set_rank(interaction.guild_id, user.id, rank), ephemeral=True)

@bot.tree.command(name="admin_reset", description="Admin: reset a player's streak.")
@app_commands.checks.has_permissions(manage_guild=True)
async def admin_reset(interaction: discord.Interaction, user: discord.Member):
    await interaction.response.send_message(bot.ranking.admin_reset(interaction.guild_id, user.id), ephemeral=True)

@bot.tree.command(name="admin_skip", description="Admin: manually allow a player to be skipped.")
@app_commands.checks.has_permissions(manage_guild=True)
async def admin_skip(interaction: discord.Interaction, user: discord.Member):
    await interaction.response.send_message(bot.ranking.admin_skip(interaction.guild_id, user.id), ephemeral=True)

@bot.tree.command(name="admin_freeze", description="Admin: freeze a player.")
@app_commands.checks.has_permissions(manage_guild=True)
async def admin_freeze(interaction: discord.Interaction, user: discord.Member):
    await interaction.response.send_message(bot.ranking.admin_freeze(interaction.guild_id, user.id), ephemeral=True)

@bot.tree.command(name="admin_unfreeze", description="Admin: unfreeze a player.")
@app_commands.checks.has_permissions(manage_guild=True)
async def admin_unfreeze(interaction: discord.Interaction, user: discord.Member):
    await interaction.response.send_message(bot.ranking.admin_unfreeze(interaction.guild_id, user.id), ephemeral=True)

class ChallengeView(discord.ui.View):
    def __init__(self, bot_instance, duel_id, target_id):
        super().__init__(timeout=None)
        self.bot_instance = bot_instance
        self.duel_id = duel_id
        self.target_id = target_id

    @discord.ui.button(label="Accept", style=discord.ButtonStyle.success, emoji="✅")
    async def accept(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.target_id:
            await interaction.response.send_message("This challenge is not yours.", ephemeral=True)
            return
        result = self.bot_instance.ranking.accept_duel(self.duel_id)
        if isinstance(result, str):
            await interaction.response.send_message(result, ephemeral=True)
            return
        button.disabled = True
        await interaction.response.edit_message(view=self)
        await interaction.followup.send(
            f"⚔️ Duel accepted! Result must be submitted by <t:{int(result['deadline'].timestamp())}:R>."
        )

    @discord.ui.button(label="Decline", style=discord.ButtonStyle.danger, emoji="❌")
    async def decline(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.target_id:
            await interaction.response.send_message("This challenge is not yours.", ephemeral=True)
            return
        self.bot_instance.ranking.decline_duel(self.duel_id)
        button.disabled = True
        await interaction.response.edit_message(view=self)
        await interaction.followup.send("Challenge declined.")

class ResultView(discord.ui.View):
    def __init__(self, bot_instance, duel_id, loser_id):
        super().__init__(timeout=None)
        self.bot_instance = bot_instance
        self.duel_id = duel_id
        self.loser_id = loser_id

    @discord.ui.button(label="Confirm Result", style=discord.ButtonStyle.success, emoji="✅")
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.loser_id:
            await interaction.response.send_message("Only the opponent can confirm this result.", ephemeral=True)
            return
        outcome = self.bot_instance.ranking.confirm_result(self.duel_id)
        if isinstance(outcome, str):
            await interaction.response.send_message(outcome, ephemeral=True)
            return
        await interaction.response.edit_message(content=f"✅ Result confirmed. <@{outcome['winner_id']}> wins.", embed=None, view=None)

    @discord.ui.button(label="Dispute Result", style=discord.ButtonStyle.danger, emoji="⚠️")
    async def dispute(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.loser_id:
            await interaction.response.send_message("Only the opponent can dispute this result.", ephemeral=True)
            return
        self.bot_instance.ranking.dispute_result(self.duel_id)
        await interaction.response.edit_message(content="⚠️ Result disputed. Staff must resolve the duel.", embed=None, view=None)

@bot.event
async def on_ready():
    print(f"Logged in as {bot.user} (ID: {bot.user.id})")

bot.run(TOKEN)
