"""The telemetry figures match the usage logs. Run: python tests/test_telemetry.py"""
import importlib.util, json, sqlite3, sys, tempfile, time, unittest
from datetime import datetime, timezone
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "hub-files" / ".claude" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import telemetry as t  # noqa: E402

NOON = datetime.now().replace(hour=12, minute=0, second=0, microsecond=0).timestamp()
DAY = 86400
M = 1_000_000


def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Base(unittest.TestCase):
    """A home folder with the hub at <tmp>/data/hub and one project, "Ejad HR" (tickets EJA-NNN)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name).resolve() / "home"
        self.data = self.home.parent / "data"
        self.hub, self.project = self.data / "hub", self.data / "fleets" / "Ejad" / "ejad-hr"
        for d in (self.hub, self.project, self.data / "router", self.home / ".workov"):
            d.mkdir(parents=True)
        self.put(self.home / ".workov" / "location.json", {"root": str(self.data)})
        self.put(self.home / ".workov" / "fleets.json", [{"name": "Ejad HR", "root": str(self.project)}])
        self.n = 0

    def put(self, path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding="utf-8")

    def claude(self, folder, *, model="claude-sonnet-5-6", ts=None, session="s1", first=None, sub=None, meta=None, w1=0, i=0, o=0, cr=0, cc=0, **rec):
        """One answer in the log of a session that ran in `folder`."""
        self.n += 1
        d = self.home / ".claude" / "projects" / t.re.sub(r"[^A-Za-z0-9]", "-", str(folder))
        f = d / (session + ".jsonl") if not sub else d / session / "subagents" / ("agent-" + sub + ".jsonl")
        f.parent.mkdir(parents=True, exist_ok=True)
        if meta:
            self.put(f.with_suffix(".meta.json"), meta)
        usage = {"input_tokens": i, "output_tokens": o, "cache_read_input_tokens": cr, "cache_creation_input_tokens": cc,
                 "cache_creation": {"ephemeral_1h_input_tokens": w1, "ephemeral_5m_input_tokens": cc - w1}}
        lines = [{"type": "user", "message": {"role": "user", "content": first}}] if first else []
        lines.append({"type": "assistant", "timestamp": iso(ts or NOON), "sessionId": session, "requestId": f"r{self.n}", "cwd": str(folder),
                      "message": {"id": f"m{self.n}", "model": model, "usage": usage}, **rec})
        with open(f, "a", encoding="utf-8") as out:
            out.writelines(json.dumps(x, separators=(",", ":")) + "\n" for x in lines)
        return f

    def get(self, window="all", now=None, **kw):
        return t.get_telemetry(window, repo_root=self.hub, home=self.home, now=now or NOON + 3600, **kw)


class Prices(Base):
    def test_each_claude_model_has_its_own_price(self):
        for model, usd in (("claude-opus-5-6", 4 + 20 + 0.2), ("claude-opus-4-8", 5 + 25 + 0.5), ("claude-opus-4-1-20250805", 15 + 75 + 1.5),
                           ("claude-sonnet-5-5", 2 + 10 + 0.1), ("claude-sonnet-4-6", 3 + 15 + 0.3), ("claude-fable-5-2", 8 + 40 + 0.2)):
            self.claude(self.hub, model=model, i=M, o=M, cr=M)
            self.assertAlmostEqual(self.get()["byModel"][model]["cost"], usd, 3, model)

    def test_haiku_costs_more_for_a_long_prompt(self):
        self.claude(self.hub, model="claude-haiku-5-5", i=100_000)
        self.assertAlmostEqual(self.get()["totalCost"], 0.01, 4)
        self.claude(self.hub, model="claude-haiku-5-5", i=200_000)
        self.assertAlmostEqual(self.get()["totalCost"], 0.01 + 0.1, 4)

    def test_presets_of_an_old_setup_are_ignored_and_own_prices_win(self):
        self.claude(self.hub, model="claude-opus-5-5", i=M)
        cfg = self.hub / "specs" / "worker-fleet.config.json"
        self.put(cfg, {"telemetry": {"rates": {"opus": {"in": 15, "out": 75, "cache": 1.5}}}})
        self.assertAlmostEqual(self.get()["totalCost"], 4, 3)
        self.put(cfg, {"telemetry": {"rates": {"opus": {"in": 1, "out": 2, "cache": 0.1}}}})
        self.assertAlmostEqual(self.get()["totalCost"], 1, 3)

    def test_a_model_without_a_price_is_not_given_another_models_price(self):
        self.claude(self.hub, model="nvidia/nemotron", i=M)
        got = self.get()
        self.assertEqual((got["totalCost"], got["totalTokens"], got["unknownModels"]), (0, M, ["nvidia/nemotron"]))

    def test_against_a_cap_a_model_without_a_price_counts_at_the_highest_one(self):
        self.put(self.hub / "job" / "router-state.json", {"startedAt": iso(NOON - DAY), "budgetSince": {"028": iso(NOON - DAY)}})
        self.claude(self.hub, model="nvidia/nemotron", i=M, gitBranch="feat/028-x")
        got = self.get()
        self.assertEqual((got["totalCost"], got["byTicket"]["028"]["cost"], got["byTicketBudget"]["028"]["cost"]), (0, 0, 15))

    def test_setup_writes_the_same_table(self):
        spec = importlib.util.spec_from_file_location("apply_setup", SCRIPTS / "apply-setup.py")
        setup = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(setup)
        self.assertEqual(setup.DEFAULT_TELEMETRY_RATES, t._FALLBACK_RATES)


class CacheWrites(Base):
    def test_cache_writes_are_tokens_and_a_one_hour_write_costs_more(self):
        self.claude(self.hub, cr=8 * M, cc=2 * M, w1=M)
        got = self.get()
        self.assertEqual((got["totalTokens"], got["cacheHitRate"]), (10 * M, 80.0))
        self.assertAlmostEqual(got["totalCost"], 8 * 0.1 + 2 * 1.25 + 2 * 2, 3)
        self.assertAlmostEqual(got["cacheSavings"], 10 * 2 - 7.3, 3)


class OpenCode(Base):
    def session(self, *answers, sid="ses_1", total=None, folder=None):
        """answers: (ts, input tokens); total: the input tokens of the whole session."""
        db = self.home / ".local" / "share" / "opencode" / "opencode.db"
        db.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(db)
        conn.execute("CREATE TABLE IF NOT EXISTS session_v2 (id, parent_id, title, agent, model, directory, time_created, time_updated, tokens_input, "
                     "tokens_output, tokens_reasoning, tokens_cache_read, tokens_cache_write, cost)")
        conn.execute("CREATE TABLE IF NOT EXISTS session_message (id, session_id, type, time_created, data)")
        conn.execute("DELETE FROM session_v2 WHERE id = ?", (sid,))
        conn.execute("DELETE FROM session_message WHERE session_id = ?", (sid,))
        ms = [int(ts * 1000) for ts, _ in answers]
        conn.execute("INSERT INTO session_v2 VALUES (?,NULL,'','router',NULL,?,?,?,?,0,0,0,0,0)", (
            sid, str(folder or self.data / "router").replace("\\", "/"), min(ms), max(ms), total or sum(n for _, n in answers)))
        for x, (ts, n) in enumerate(answers):
            conn.execute("INSERT INTO session_message VALUES (?,?,'assistant',?,?)", (f"msg_{x}", sid, int(ts * 1000), json.dumps({
                "agent": "router", "model": {"id": "nvidia/nemotron", "providerID": "nvidia"}, "cost": 0,
                "tokens": {"input": n, "output": 0, "reasoning": 0, "cache": {"read": 0, "write": 0}}})))
        conn.commit()
        conn.close()

    def test_today_has_only_todays_part_of_a_session(self):
        self.session((NOON - DAY, 700), (NOON, 30))
        self.assertEqual((self.get()["totalTokens"], self.get("today")["totalTokens"]), (730, 30))
        self.assertEqual(self.get()["harnesses"]["opencode"]["sessions"], 1)
        self.assertEqual(list(self.get()["byModel"]), ["nvidia/nemotron"])

    def test_the_part_of_the_total_without_a_message_still_counts(self):
        self.session((NOON, 30), total=50)
        self.assertEqual(self.get()["totalTokens"], 50)

    def test_a_session_that_goes_on_is_read_again(self):
        self.session((NOON, 30))
        self.get()
        self.session((NOON, 30), (NOON + 60, 5))
        self.assertEqual(self.get()["totalTokens"], 35)


class MovedData(Base):
    def test_the_logs_from_before_the_data_folder_moved_still_count(self):
        old = self.home / "Workov"
        self.claude(old / "hub", i=1)
        self.claude(old / "fleets" / "Ejad HR", i=10)
        self.claude(old / "fleets" / "Ejad HR-018-tasks", i=100, gitBranch="feat/018-tasks")
        self.claude(old / "fleets" / "ejad-hr", i=1000)
        self.claude(self.project, i=10_000)
        self.claude(self.home / "github", i=100_000)  # not Workov's
        got = self.get()
        self.assertEqual(got["totalTokens"], 11_111)
        self.assertEqual(got["byTicket"]["EJA-018"]["tokens"], 100)


class Roles(Base):
    def roles(self):
        return {r: v["tokens"] for r, v in self.get()["byRole"].items() if v["tokens"]}

    def test_chats_have_their_own_role(self):
        self.claude(self.hub, first="can you check the router?", entrypoint="sdk-ts", i=1)
        self.claude(self.hub, sub="a1", meta={"agentType": "general-purpose"}, first="look at x", entrypoint="sdk-ts", attributionAgent="general-purpose", i=10)
        self.claude(self.hub / "job", session="s2", entrypoint="sdk-cli", first="hello", i=100)
        self.claude(self.hub, session="s3", entrypoint="cli", first="hello", i=1000)
        self.assertEqual(self.roles(), {"chat": 111, "other": 1000})

    def test_a_fleet_run_is_not_a_chat(self):
        ticket = self.project.parent / "ejad-hr-tickets" / "028-dashboard-home"
        self.claude(ticket, first="Build ticket 028 solo.", entrypoint="sdk-cli", i=1)
        self.claude(ticket, session="s2", entrypoint="sdk-cli", i=10)
        self.claude(ticket, session="s2", sub="a1", meta={"agentType": "general-purpose"}, entrypoint="sdk-cli", i=100)
        self.claude(self.project, session="s3", first="Write the ticket `specs/tickets/030-x`.", entrypoint="sdk-ts", i=1000)
        self.claude(self.project, session="s4", first="Design the mockup of the ticket `x`.", entrypoint="sdk-cli", i=10_000)
        self.claude(ticket, session="s5", sub="a2", meta={"agentType": "tester"}, entrypoint="sdk-cli", i=100_000)
        self.assertEqual(self.roles(), {"worker": 111, "planner": 1000, "designer": 10_000, "tester": 100_000})


class Runs(Base):
    def setUp(self):
        super().setUp()
        self.put(self.project / "job" / "router-state.json", {"startedAt": iso(NOON - DAY), "budgetSince": {"028": iso(NOON - 60)}})
        self.claude(self.project, session="s0", ts=NOON - 2 * DAY, i=1)
        self.claude(self.project, session="s1", ts=NOON - 120, i=10, gitBranch="feat/028-x")
        self.claude(self.project, session="s2", ts=NOON, i=100, gitBranch="feat/028-x")
        self.claude(self.hub, session="s3", ts=NOON, i=1000)

    def test_this_run_is_each_project_since_its_own_start(self):
        got = self.get("run")
        self.assertEqual((got["totalTokens"], self.get()["totalTokens"]), (110, 1111))
        self.assertIn("each project", got["windowNote"])

    def test_the_spend_of_a_ticket_since_its_first_dispatch(self):
        got = self.get()
        self.assertEqual((got["byTicket"]["EJA-028"]["tokens"], got["byTicketCounted"]["EJA-028"]["tokens"]), (110, 100))
        self.assertEqual(got["byTicketBudget"], {}, "showing the spend must not switch on a cap")

    def test_without_any_run_everything_is_shown(self):
        (self.project / "job" / "router-state.json").unlink()
        got = self.get("run")
        self.assertEqual((got["totalTokens"], got["windowNote"]), (1111, "no job/router-state.json - showing all"))


class KeptDays(Base):
    def test_a_day_stays_when_its_logs_are_deleted(self):
        old = self.claude(self.project, session="s0", ts=NOON - 40 * DAY, model="claude-haiku-5-5", i=200_000, gitBranch="feat/028-x")
        self.claude(self.hub, session="s1", i=7)
        before = self.get()
        t.snapshot_history(self.hub, home=self.home, now=NOON + 3600)
        self.assertEqual(self.get(), before, "nothing is counted twice")
        old.unlink()
        after = self.get()
        for key in ("totalTokens", "totalCost", "byTicket", "byRole", "byModel", "harnesses", "countedFrom"):
            self.assertEqual(after[key], before[key], key)
        self.assertEqual(self.get("today")["totalTokens"], 7)
        t.snapshot_history(self.hub, home=self.home, now=NOON + 7200)
        self.assertEqual(self.get()["totalTokens"], before["totalTokens"], "the next snapshot keeps the day")

    def test_a_broken_file_is_ignored(self):
        self.claude(self.hub, i=7)
        self.put(self.hub / "job" / "telemetry-days.json", {"days": {"2026-01-01": [{"h": "claude"}], "x": 1, "2026-01-02": None}})
        self.assertEqual(self.get()["totalTokens"], 7)

    def test_the_trend_starts_again_with_the_new_figures(self):
        path = self.hub / "job" / "telemetry-history.json"
        self.put(path, {"entries": [{"ts": iso(NOON - DAY), "totalCost": 595}]})
        self.assertEqual(len(t.read_history(self.hub)), 1)
        self.claude(self.hub, i=7)
        t.snapshot_history(self.hub, home=self.home, now=NOON)
        t.snapshot_history(self.hub, home=self.home, now=NOON + 3600)
        self.assertEqual([e["totalTokens"] for e in t.read_history(self.hub)], [7, 7])
        self.assertEqual(len(json.loads(path.read_text(encoding="utf-8"))["entries"]), 3, "the old entries stay in the file")


if __name__ == "__main__":
    unittest.main()
