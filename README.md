# Discord Ranking & Duel Bot

Python Discord bot for the custom ranking/duel system.

## Features
- Self-service `/rank_join` and `/rank_leave`
- Ranking and profiles
- Direct challenges and streak-based jump challenges
- 72-hour challenge response timer
- Green Accept button
- 10-hour result deadline
- Result confirmation/dispute buttons
- Streaks begin at 5 and cap at 20
- Winning a streak jump swaps only the challenger and target; players in between are unaffected
- Streak resets on a loss
- Automatic leaderboard rank movement
- Top 3 medals in profile display
- SQLite persistence
- Admin rank/freeze/reset controls

The implementation uses Discord application commands and message components/buttons, which are supported by discord.py 2.x. See the official docs: https://discordpy.readthedocs.io/en/stable/interactions/api.html

## Setup

1. Install Python 3.11+.
2. Create a Discord application and bot in the Discord Developer Portal.
3. Enable the Server Members Intent if you need member data.
4. Invite the bot with the `bot` and `applications.commands` scopes.
5. Give it permissions to send messages, embed links, and use application commands.
6. Copy `.env.example` to `.env`.
7. Put the bot token in `DISCORD_TOKEN`.
8. Put your server ID in `GUILD_ID`.
9. Install dependencies:

   pip install -r requirements.txt

10. Start:

   python bot.py

For development, setting GUILD_ID makes slash-command syncing fast for that one server.

## Important

This is a working foundation, but the exact server rules should be tested before competitive use. In particular, decide whether automatic 72-hour wins should count toward streaks, and whether a result submitted by one player should require explicit confirmation by the opponent (this project requires confirmation).

Never share your bot token.
