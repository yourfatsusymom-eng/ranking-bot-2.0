from datetime import datetime, timezone, timedelta
import discord

from config import (
    CHALLENGE_HOURS, RESULT_HOURS, NORMAL_RANKUP_HOURS,
    TOP3_RANKUP_DAYS, INACTIVITY_DAYS, STREAK_START, MAX_STREAK
)

def dt(s):
    return datetime.fromisoformat(s) if s else None

class RankingManager:
    def __init__(self, db):
        self.db = db

    def join(self, guild_id, user_id, display_name):
        if self.db.fetchone("SELECT 1 FROM players WHERE guild_id=? AND user_id=?", (guild_id, user_id)):
            return "You are already in the ranking."
        row = self.db.fetchone("SELECT COALESCE(MAX(rank), 0) AS r FROM players WHERE guild_id=?", (guild_id,))
        rank = row["r"] + 1
        now = self.db.now()
        self.db.execute(
            "INSERT INTO players(guild_id,user_id,display_name,rank,joined_at,highest_rank) VALUES(?,?,?,?,?,?)",
            (guild_id,user_id,display_name,rank,now,rank)
        )
        return f"You joined the ranking at **#{rank}**."

    def leave(self, guild_id, user_id):
        p = self.profile(guild_id, user_id)
        if not p:
            return "You are not in the ranking."
        if self.db.fetchone(
            "SELECT 1 FROM duels WHERE guild_id=? AND status IN ('PENDING','ACCEPTED','RESULT_SUBMITTED') AND (challenger_id=? OR challenged_id=?)",
            (guild_id,user_id,user_id)
        ):
            return "You cannot leave while you have an active duel."
        old_rank = p["rank"]
        self.db.execute("DELETE FROM players WHERE guild_id=? AND user_id=?", (guild_id,user_id))
        self.db.execute("UPDATE players SET rank=rank-1 WHERE guild_id=? AND rank>?", (guild_id,old_rank))
        return "You left the ranking. Everyone below you moved up one position."

    def profile(self, guild_id, user_id):
        return self.db.fetchone("SELECT * FROM players WHERE guild_id=? AND user_id=?", (guild_id,user_id))

    def leaderboard(self, guild_id):
        return self.db.fetchall("SELECT * FROM players WHERE guild_id=? ORDER BY rank", (guild_id,))

    def active_duel_for(self, guild_id, user_id):
        return self.db.fetchone(
            "SELECT * FROM duels WHERE guild_id=? AND status IN ('PENDING','ACCEPTED','RESULT_SUBMITTED') AND (challenger_id=? OR challenged_id=?) ORDER BY id DESC LIMIT 1",
            (guild_id,user_id,user_id)
        )

    def eligible_target_rank(self, player):
        streak = min(max(player["streak"], 0), MAX_STREAK)
        if streak >= STREAK_START:
            return max(1, player["rank"] - streak)
        return max(1, player["rank"] - 1)

    def can_rank_up(self, p):
        last = dt(p["last_duel_at"])
        if not last:
            return True
        cooldown = timedelta(days=TOP3_RANKUP_DAYS) if p["rank"] <= 3 else timedelta(hours=NORMAL_RANKUP_HOURS)
        return datetime.now(timezone.utc) >= last + cooldown

    def create_challenge(self, guild_id, challenger_id, target_id, channel_id):
        c = self.profile(guild_id, challenger_id)
        t = self.profile(guild_id, target_id)
        if not c or not t:
            return "Both players must be in the ranking."
        if c["frozen"] or t["frozen"]:
            return "One of the players is frozen."
        if c["vacation_until"] and dt(c["vacation_until"]) > datetime.now(timezone.utc):
            return "You are on vacation."
        if t["vacation_until"] and dt(t["vacation_until"]) > datetime.now(timezone.utc):
            return "That player is on vacation."
        if self.active_duel_for(guild_id, challenger_id):
            return "You already have an active duel."
        if self.active_duel_for(guild_id, target_id):
            return "That player already has an active duel."
        if not self.can_rank_up(c):
            return "You are still on a rank-up cooldown."
        target_rank = self.eligible_target_rank(c)
        if t["rank"] != target_rank:
            return f"You can challenge **#{target_rank}**, not #{t['rank']}."
        now = datetime.now(timezone.utc)
        deadline = now + timedelta(hours=CHALLENGE_HOURS)
        cur = self.db.execute(
            """INSERT INTO duels(guild_id,challenger_id,challenged_id,challenger_rank,challenged_rank,status,created_at,response_deadline,channel_id)
               VALUES(?,?,?,?,?,?,?,?,?)""",
            (guild_id,challenger_id,target_id,c["rank"],t["rank"],"PENDING",now.isoformat(),deadline.isoformat(),channel_id)
        )
        return {"duel_id":cur.lastrowid,"deadline":deadline,"challenger_rank":c["rank"],"target_rank":t["rank"]}

    def accept_duel(self, duel_id):
        d = self.db.fetchone("SELECT * FROM duels WHERE id=?", (duel_id,))
        if not d or d["status"] != "PENDING":
            return "This challenge is no longer active."
        if dt(d["response_deadline"]) < datetime.now(timezone.utc):
            return "The 72-hour response deadline has expired."
        now = datetime.now(timezone.utc)
        deadline = now + timedelta(hours=RESULT_HOURS)
        self.db.execute("UPDATE duels SET status='ACCEPTED',accepted_at=?,result_deadline=? WHERE id=?",
                        (now.isoformat(),deadline.isoformat(),duel_id))
        # Reserve ranks by storing the original positions. No rank change happens until confirmation.
        return {"deadline":deadline}

    def decline_duel(self, duel_id):
        self.db.execute("UPDATE duels SET status='DECLINED' WHERE id=? AND status='PENDING'", (duel_id,))

    def submit_result(self, guild_id, submitter_id, winner_id, channel_id):
        d = self.db.fetchone(
            "SELECT * FROM duels WHERE guild_id=? AND status='ACCEPTED' AND (challenger_id=? OR challenged_id=?) ORDER BY id DESC LIMIT 1",
            (guild_id,submitter_id,submitter_id)
        )
        if not d:
            return "You have no accepted duel waiting for a result."
        if dt(d["result_deadline"]) < datetime.now(timezone.utc):
            return "The 10-hour result deadline has expired."
        if winner_id not in (d["challenger_id"], d["challenged_id"]):
            return "The winner must be one of the two duelists."
        loser_id = d["challenged_id"] if winner_id == d["challenger_id"] else d["challenger_id"]
        now = datetime.now(timezone.utc)
        self.db.execute(
            "UPDATE duels SET status='RESULT_SUBMITTED',winner_id=?,result_submitted_at=?,channel_id=? WHERE id=?",
            (winner_id,now.isoformat(),channel_id,d["id"])
        )
        return {"duel_id":d["id"],"winner_id":winner_id,"loser_id":loser_id}

    def confirm_result(self, duel_id):
        d = self.db.fetchone("SELECT * FROM duels WHERE id=?", (duel_id,))
        if not d or d["status"] != "RESULT_SUBMITTED":
            return "This result is not awaiting confirmation."
        if dt(d["result_deadline"]) < datetime.now(timezone.utc):
            return "The result confirmation deadline has expired."
        self.finalize(d)
        return {"winner_id":d["winner_id"]}

    def dispute_result(self, duel_id):
        self.db.execute("UPDATE duels SET dispute=1,status='DISPUTED' WHERE id=? AND status='RESULT_SUBMITTED'", (duel_id,))

    def finalize(self, d):
        winner = self.profile(d["guild_id"], d["winner_id"])
        loser = self.profile(d["guild_id"], d["challenged_id"] if d["winner_id"] == d["challenger_id"] else d["challenger_id"])
        if not winner or not loser:
            return
        wr, lr = winner["rank"], loser["rank"]

        # Streak jump:
        # If the challenger used a streak to challenge someone several ranks above
        # and the challenger wins, ONLY the two duelists swap places.
        # Everyone between them keeps exactly the same rank.
        is_streak_jump = (
            d["winner_id"] == d["challenger_id"]
            and d["challenger_rank"] > d["challenged_rank"] + 1
        )

        if is_streak_jump:
            self.db.execute(
                "UPDATE players SET rank=? WHERE guild_id=? AND user_id=?",
                (lr, d["guild_id"], winner["user_id"])
            )
            self.db.execute(
                "UPDATE players SET rank=? WHERE guild_id=? AND user_id=?",
                (wr, d["guild_id"], loser["user_id"])
            )
        elif wr > lr:
            # Normal upward win: swap the two positions and move intervening
            # players down by one.
            self.db.execute(
                "UPDATE players SET rank=rank+1 WHERE guild_id=? AND rank>=? AND rank<?",
                (d["guild_id"], lr, wr)
            )
            self.db.execute(
                "UPDATE players SET rank=? WHERE guild_id=? AND user_id=?",
                (lr, d["guild_id"], winner["user_id"])
            )
            self.db.execute(
                "UPDATE players SET rank=? WHERE guild_id=? AND user_id=?",
                (lr + 1, d["guild_id"], loser["user_id"])
            )
        else:
            # Preserve the existing behavior for a duel where the higher-ranked
            # player wins.
            self.db.execute(
                "UPDATE players SET rank=rank-1 WHERE guild_id=? AND rank>? AND rank<=?",
                (d["guild_id"], wr, lr)
            )
            self.db.execute(
                "UPDATE players SET rank=? WHERE guild_id=? AND user_id=?",
                (wr, d["guild_id"], winner["user_id"])
            )
            self.db.execute(
                "UPDATE players SET rank=? WHERE guild_id=? AND user_id=?",
                (wr + 1, d["guild_id"], loser["user_id"])
            )
        new_streak = min(winner["streak"] + 1, MAX_STREAK)
        self.db.execute(
            "UPDATE players SET wins=wins+1,streak=?,best_streak=MAX(best_streak,?),highest_rank=MIN(highest_rank,?),last_duel_at=? WHERE guild_id=? AND user_id=?",
            (new_streak,new_streak,lr,self.db.now(),d["guild_id"],winner["user_id"])
        )
        self.db.execute(
            "UPDATE players SET losses=losses+1,streak=0,last_duel_at=? WHERE guild_id=? AND user_id=?",
            (self.db.now(),d["guild_id"],loser["user_id"])
        )
        self.db.execute("UPDATE duels SET status='COMPLETED' WHERE id=?", (d["id"],))
        self.db.execute(
            "INSERT INTO history(guild_id,winner_id,loser_id,opponent_id,won,created_at) VALUES(?,?,?,?,?,?)",
            (d["guild_id"],winner["user_id"],loser["user_id"],loser["user_id"],1,self.db.now())
        )
        self.db.execute(
            "INSERT INTO history(guild_id,winner_id,loser_id,opponent_id,won,created_at) VALUES(?,?,?,?,?,?)",
            (d["guild_id"],winner["user_id"],loser["user_id"],winner["user_id"],0,self.db.now())
        )

    def recover_expired_duels(self):
        self.process_expired()

    def process_expired(self):
        now = datetime.now(timezone.utc)
        messages = []
        for d in self.db.fetchall("SELECT * FROM duels WHERE status IN ('PENDING','ACCEPTED','RESULT_SUBMITTED')"):
            if d["status"] == "PENDING" and dt(d["response_deadline"]) <= now:
                self.db.execute("UPDATE duels SET status='AUTO_WIN',winner_id=? WHERE id=?", (d["challenger_id"],d["id"]))
                # Auto-win has the same rank movement as a normal win, but no streak is awarded because no match was played.
                self.finalize_auto(d)
                messages.append({"channel_id":d["channel_id"],"message":f"⏰ <@{d['challenged_id']}> did not respond within 72 hours. <@{d['challenger_id']}> automatically takes the rank."})
            elif d["status"] in ("ACCEPTED","RESULT_SUBMITTED") and dt(d["result_deadline"]) <= now:
                self.db.execute("UPDATE duels SET status='EXPIRED' WHERE id=?", (d["id"],))
                messages.append({"channel_id":d["channel_id"],"message":f"⏰ Duel #{d['id']} expired without a confirmed result. No rank change was applied."})
        return messages

    def finalize_auto(self, d):
        c = self.profile(d["guild_id"], d["challenger_id"])
        t = self.profile(d["guild_id"], d["challenged_id"])
        if not c or not t:
            return
        cr, tr = c["rank"], t["rank"]
        if cr > tr:
            self.db.execute("UPDATE players SET rank=rank+1 WHERE guild_id=? AND rank>=? AND rank<?", (d["guild_id"],tr,cr))
            self.db.execute("UPDATE players SET rank=? WHERE guild_id=? AND user_id=?", (tr,d["guild_id"],c["user_id"]))
            self.db.execute("UPDATE players SET rank=? WHERE guild_id=? AND user_id=?", (tr+1,d["guild_id"],t["user_id"]))
        self.db.execute("UPDATE duels SET status='COMPLETED' WHERE id=?", (d["id"],))

    def duels(self, guild_id, user_id):
        return self.db.fetchall("SELECT * FROM duels WHERE guild_id=? AND (challenger_id=? OR challenged_id=?) ORDER BY id DESC LIMIT 20", (guild_id,user_id,user_id))

    def history(self, guild_id, user_id):
        return self.db.fetchall("SELECT * FROM history WHERE guild_id=? AND (winner_id=? OR loser_id=?) ORDER BY id DESC LIMIT 20", (guild_id,user_id,user_id))

    def profile_embed(self, p):
        total = p["wins"] + p["losses"]
        wr = (p["wins"] / total * 100) if total else 0
        medal = {1:"🥇",2:"🥈",3:"🥉"}.get(p["rank"], "")
        streak = f"🔥 {p['streak']}" if p["streak"] >= STREAK_START else "—"
        e = discord.Embed(title=f"{medal} {p['display_name']}", description=f"Rank **#{p['rank']}**")
        e.add_field(name="Streak", value=streak)
        e.add_field(name="Wins / Losses", value=f"{p['wins']} / {p['losses']}")
        e.add_field(name="Win Rate", value=f"{wr:.1f}%")
        e.add_field(name="Best Streak", value=str(p["best_streak"]))
        e.add_field(name="Highest Rank", value=f"#{p['highest_rank']}")
        return e

    def admin_set_rank(self, guild_id, user_id, new_rank):
        p = self.profile(guild_id,user_id)
        if not p: return "Player is not ranked."
        rows = self.leaderboard(guild_id)
        max_rank = len(rows)
        new_rank = max(1,min(new_rank,max_rank))
        old = p["rank"]
        if old == new_rank: return "Rank unchanged."
        if new_rank < old:
            self.db.execute("UPDATE players SET rank=rank+1 WHERE guild_id=? AND rank>=? AND rank<?", (guild_id,new_rank,old))
        else:
            self.db.execute("UPDATE players SET rank=rank-1 WHERE guild_id=? AND rank>? AND rank<=?", (guild_id,old,new_rank))
        self.db.execute("UPDATE players SET rank=? WHERE guild_id=? AND user_id=?", (new_rank,guild_id,user_id))
        return f"Rank changed from #{old} to #{new_rank}."

    def admin_reset(self,guild_id,user_id):
        self.db.execute("UPDATE players SET streak=0 WHERE guild_id=? AND user_id=?", (guild_id,user_id))
        return "Streak reset."

    def admin_skip(self,guild_id,user_id):
        return "Manual skip is enabled for staff; use the next eligible challenge after confirming the inactivity case."

    def admin_freeze(self,guild_id,user_id):
        self.db.execute("UPDATE players SET frozen=1 WHERE guild_id=? AND user_id=?", (guild_id,user_id))
        return "Player frozen."

    def admin_unfreeze(self,guild_id,user_id):
        self.db.execute("UPDATE players SET frozen=0 WHERE guild_id=? AND user_id=?", (guild_id,user_id))
        return "Player unfrozen."
