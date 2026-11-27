import io
import json
import os
import pathlib
import sys
import tempfile
import time
import unittest
import urllib.request
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "plugin"))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import fixtures  # noqa: E402
from agent_monitor import api, common, dispatch, http_server, mcp_server, registry, state  # noqa: E402
from agent_monitor.sources import antigravity, claude, codex  # noqa: E402


class Env(unittest.TestCase):
    """Each test gets empty agent homes and its own monitor home."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = pathlib.Path(self.tmp.name)
        self.codex_home, self.ag_home, self.claude_home, self.mon_home = (
            base / "codex", base / "ag", base / "claude", base / "mon")
        for p in (self.codex_home, self.ag_home, self.claude_home):
            p.mkdir()
        self.env = mock.patch.dict(os.environ, {
            "CODEX_HOME": str(self.codex_home), "ANTIGRAVITY_HOME": str(self.ag_home),
            "CLAUDE_CONFIG_DIR": str(self.claude_home), "AGENT_MONITOR_HOME": str(self.mon_home),
            "AGENT_MONITOR_HTTP": "0", "AGENT_MONITOR_SOURCES": "", "AGENT_MONITOR_CODEX": "",
        })
        self.env.start()
        for mod in (codex, antigravity, claude):
            mod._cache.clear()
            mod._watched.clear()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()


class CommonTests(unittest.TestCase):
    def test_parse_dt_handles_go_nanoseconds_and_sentinels(self):
        self.assertIsNotNone(common.parse_dt("2026-11-27 16:38:40.9601767+00:00"))
        self.assertIsNone(common.parse_dt("0001-01-01 00:00:00+00:00"))
        self.assertEqual(common.to_ms(1700000000), 1700000000000)

    def test_file_uri_to_path(self):
        p = common.file_uri_to_path("file:///h%3A/WeChat%20Projects")
        self.assertTrue(p.lower().endswith("wechat projects"))

    def test_maybe_json_and_clip(self):
        self.assertEqual(common.maybe_json('"E:\\\\a"'), "E:\\a")
        self.assertEqual(common.maybe_json("plain"), "plain")
        self.assertTrue(common.clip("x" * 50, 10).startswith("x" * 10))

    def test_pid_alive(self):
        self.assertTrue(common.pid_alive(os.getpid()))
        self.assertFalse(common.pid_alive(0))
        self.assertFalse(common.pid_alive("nope"))


class CodexSourceTests(Env):
    def test_rollout_parsed_and_db_metadata_used(self):
        rollout = fixtures.make_codex(self.codex_home, cwd="/work/demo")
        fixtures.make_codex_db(self.codex_home, rollout, "019a-test-codex", "/work/demo")
        sessions = codex.list_sessions(limit=5)
        self.assertEqual(len(sessions), 1)
        s = sessions[0]
        self.assertEqual(s["key"], "codex:019a-test-codex")
        self.assertEqual(s["title"], "DB title")
        self.assertEqual(s["effort"], "high")
        self.assertEqual(s["source"], "exec")
        turn = s["turns"][0]
        self.assertEqual(turn["prompt"], "Fix the bug")  # discipline footer stripped
        self.assertEqual(turn["status"], "completed")
        self.assertEqual(turn["final_message"], "Fixed app.py; tests pass.")
        kinds = [e["kind"] for e in turn["events"]]
        self.assertEqual(kinds, ["command", "file_change", "tool"])
        self.assertEqual(turn["events"][0]["cmd"], "pytest -q")
        self.assertEqual(turn["events"][0]["duration_s"], 2.5)
        self.assertEqual(s["tokens"]["cached"], 800)
        self.assertEqual(s["status"], "idle")

    def test_running_without_db_and_stale_detection(self):
        rollout = fixtures.make_codex(self.codex_home, running=True)
        s = codex.list_sessions()[0]
        self.assertEqual(s["status"], "running")
        old = time.time() - codex.STALE_S - 60
        os.utime(rollout, (old, old))
        codex._cache.clear()
        self.assertEqual(codex.list_sessions()[0]["status"], "stalled")

    def test_fingerprint_changes_when_rollout_grows(self):
        rollout = fixtures.make_codex(self.codex_home, running=True)
        codex.list_sessions()
        fp1 = codex.fingerprint()
        with rollout.open("a", encoding="utf-8") as fh:
            fh.write("{}\n")
        self.assertNotEqual(fp1, codex.fingerprint())


class AntigravitySourceTests(Env):
    def test_transcript_and_summary_db(self):
        fixtures.make_antigravity(self.ag_home)
        s = antigravity.list_sessions()[0]
        self.assertEqual(s["key"], "antigravity:ag-conv-1")
        self.assertEqual(s["title"], "Login page")
        self.assertEqual(s["status"], "idle")
        self.assertEqual(s["model"], "gemini-test")
        self.assertTrue(s["cwd"].lower().endswith("w"))
        self.assertEqual(s["tokens"], {"input": 550, "cached": 400, "output": 30, "total": 580})
        turn = s["turns"][0]
        self.assertEqual(turn["prompt"], "Build the login page")
        self.assertEqual(turn["final_message"], "Login page done.")
        evs = {e["kind"]: e for e in turn["events"]}
        self.assertEqual(evs["command"]["cmd"], "npm test")
        self.assertEqual(evs["command"]["exit_code"], 0)
        self.assertIn("all good", evs["command"]["output"])
        self.assertIn("+new line", evs["file_change"]["changes"][0]["diff"])
        self.assertEqual(evs["tool"]["name"], "chrome.open")
        self.assertTrue(evs["tool"]["is_error"])
        self.assertEqual(turn["status"], "completed")

    def test_running_from_db_status(self):
        fixtures.make_antigravity(self.ag_home, running_db=True)
        s = antigravity.list_sessions()[0]
        self.assertEqual(s["status"], "running")
        self.assertEqual(s["turns"][-1]["status"], "running")

    def test_transcript_without_db(self):
        t = fixtures.make_antigravity(self.ag_home)
        (self.ag_home / "conversation_summaries.db").unlink()
        os.utime(t, None)  # just written -> looks active
        s = antigravity.list_sessions()[0]
        self.assertEqual(s["title"], "Build the login page")
        self.assertEqual(s["status"], "running")


class ClaudeSourceTests(Env):
    def test_transcript_parsed(self):
        fixtures.make_claude(self.claude_home)
        s = claude.list_sessions()[0]
        self.assertEqual(s["key"], "claude:cl-sess-1")
        self.assertEqual(s["title"], "Refactor parser")
        self.assertEqual(s["status"], "idle")
        turn = s["turns"][0]
        self.assertEqual(turn["prompt"], "Refactor the parser")
        cmd = next(e for e in turn["events"] if e["kind"] == "command")
        self.assertEqual(cmd["exit_code"], 1)
        self.assertIn("FAILED", cmd["output"])
        fc = next(e for e in turn["events"] if e["kind"] == "file_change")
        self.assertIn("+x = 2", fc["changes"][0]["diff"])
        self.assertEqual(turn["final_message"], "Done refactoring.")
        self.assertNotIn("side", json.dumps(turn))  # sidechain skipped
        self.assertEqual(s["tokens"]["input"], 105)
        self.assertEqual(s["tokens"]["cached"], 90)

    def test_live_registry_marks_busy_and_never_reads_key_files(self):
        fixtures.make_claude(self.claude_home, live_status="busy")
        real_open = pathlib.Path.read_text

        def guarded(self_, *a, **k):
            if self_.suffix == ".key":
                raise AssertionError("key file must not be read")
            return real_open(self_, *a, **k)

        with mock.patch.object(pathlib.Path, "read_text", guarded):
            s = claude.list_sessions()[0]
        self.assertEqual(s["status"], "running")
        self.assertEqual(s["title"], "Live name")
        self.assertEqual(s["source"], "claude-desktop")


class StateTests(Env):
    def setUp(self):
        super().setUp()
        rollout = fixtures.make_codex(self.codex_home)
        fixtures.make_codex_db(self.codex_home, rollout, "019a-test-codex", "/work/demo")
        fixtures.make_antigravity(self.ag_home)
        fixtures.make_claude(self.claude_home)

    def test_build_state_counts_and_summaries(self):
        st = state.build_state()
        self.assertEqual({s["agent"] for s in st["sessions"]}, {"codex", "antigravity", "claude"})
        self.assertEqual(st["agents"]["codex"]["sessions"], 1)
        summary = next(s for s in st["sessions"] if s["agent"] == "claude")
        self.assertEqual(summary["cmd_count"], 1)
        self.assertEqual(summary["file_count"], 1)
        self.assertIn("Done refactoring", summary["last_activity"])
        self.assertNotIn("turns", summary)

    def test_sources_can_be_disabled(self):
        with mock.patch.dict(os.environ, {"AGENT_MONITOR_SOURCES": "codex"}):
            st = state.build_state()
        self.assertEqual({s["agent"] for s in st["sessions"]}, {"codex"})
        self.assertFalse(st["agents"]["claude"]["enabled"])

    def test_poll_fingerprint_and_detail(self):
        p = api.poll(focus="antigravity:ag-conv-1")
        self.assertTrue(p["changed"])
        self.assertEqual(p["detail"]["key"], "antigravity:ag-conv-1")
        again = api.poll(fingerprint=p["fingerprint"], focus="antigravity:ag-conv-1")
        self.assertFalse(again["changed"])

    def test_detail_respects_byte_budget(self):
        s = state.find_session("claude:cl-sess-1")
        s["turns"][0]["events"] += [{"kind": "message", "ts": 1, "text": "y" * 5000} for _ in range(100)]
        d = state.detail(s, max_bytes=60_000)
        self.assertLessEqual(len(json.dumps(d, default=str).encode()), 60_000)

    def test_digest_text(self):
        text, summary = api.session_info("codex:019a-test-codex")
        self.assertIn("$ pytest -q", text)
        self.assertIn("Final message", text)
        self.assertEqual(summary["key"], "codex:019a-test-codex")
        text, summary = api.session_info("codex:missing")
        self.assertIsNone(summary)

    def test_watch_returns_when_not_running(self):
        text, info = api.watch("claude:cl-sess-1", timeout_s=5, until="done")
        self.assertEqual(info["reason"], "done")
        self.assertIn("Refactor", text)


class DispatchTests(Env):
    def setUp(self):
        super().setUp()
        self.fake = fixtures.make_fake_codex(pathlib.Path(self.tmp.name) / "bin")
        os.environ["AGENT_MONITOR_CODEX"] = self.fake
        self.repo = pathlib.Path(self.tmp.name) / "proj"
        self.repo.mkdir()

    def test_prepare_validation(self):
        with self.assertRaises(dispatch.DispatchError):
            dispatch.prepare("")
        with self.assertRaises(dispatch.DispatchError):
            dispatch.prepare("x", mode="read-only", sandbox="workspace-write")
        with self.assertRaises(dispatch.DispatchError):
            dispatch.prepare("x", dispatch_id="bad id with spaces")
        with self.assertRaises(dispatch.DispatchError):
            dispatch.prepare("x", target_path=str(self.repo / "missing"))
        spec = dispatch.prepare("x", mode="read-only")
        self.assertEqual(spec["sandbox"], "read-only")
        self.assertTrue(spec["scratch"])
        self.assertTrue(pathlib.Path(spec["workdir"]).is_dir())

    def test_build_command(self):
        spec = dispatch.prepare("x", target_path=str(self.repo), effort="high", model="m1")
        cmd = dispatch.build_command("codex", spec)
        self.assertEqual(cmd[:4], ["codex", "exec", "-C", spec["workdir"]])
        self.assertIn("model_reasoning_effort=high", cmd)
        self.assertIn("--skip-git-repo-check", cmd)
        self.assertEqual(cmd[-2:], ["--json", "-"])
        spec = dispatch.prepare("x", sandbox="full-access", resume_session_id="abc")
        cmd = dispatch.build_command("codex", spec)
        self.assertIn("--dangerously-bypass-approvals-and-sandbox", cmd)
        self.assertNotIn("-C", cmd)
        self.assertEqual(cmd[cmd.index("resume") + 1], "abc")

    def test_git_write_task_uses_worktree(self):
        if not dispatch.shutil.which("git"):
            self.skipTest("git not installed")
        dispatch.subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        spec = dispatch.prepare("x", target_path=str(self.repo))
        self.assertTrue(spec["is_git"] and spec["use_worktree"])
        self.assertIn("--worktree", dispatch.build_command("codex", spec))
        self.assertFalse(dispatch.prepare("x", target_path=str(self.repo), in_place=True)["use_worktree"])
        self.assertFalse(dispatch.prepare("x", target_path=str(self.repo), mode="read-only")["use_worktree"])

    def test_foreground_dispatch_records_registry(self):
        entry = dispatch.start(background=False, prompt="do it", target_path=str(self.repo), host="claude",
                               dispatch_id="d-fg")
        self.assertEqual(entry["status"], "queued")
        code = dispatch.run_worker("d-fg")
        self.assertEqual(code, 0)
        done = registry.get("d-fg")
        self.assertEqual(done["status"], "completed")
        self.assertEqual(done["session_id"], "fake-thread-1")
        self.assertEqual(done["commands"], 1)
        self.assertIn("done:", done["last_message"])
        self.assertEqual(done["tokens"]["input"], 10)
        self.assertEqual(done["host"], "claude")
        self.assertTrue(any("thread.started" in l for l in dispatch.tail_log("d-fg")))

    def test_failed_dispatch_without_rollout_shows_as_session(self):
        dispatch.start(background=False, prompt="FAIL please", dispatch_id="d-fail")
        self.assertEqual(dispatch.run_worker("d-fail"), 3)
        self.assertEqual(registry.get("d-fail")["status"], "failed")
        st = state.build_state()
        s = next(s for s in st["sessions"] if "d-fail" in s["dispatch_ids"])
        self.assertEqual(s["status"], "failed")
        text, info = api.wait_dispatch("d-fail", timeout_s=2)
        self.assertTrue(info["finished"])
        self.assertIn("FAILED", text)

    def test_background_dispatch_wait_and_cancel(self):
        entry = dispatch.start(prompt="quick", dispatch_id="d-bg")
        self.assertTrue(entry.get("worker_pid"))
        text, info = api.wait_dispatch("d-bg", timeout_s=60)
        self.assertTrue(info["finished"], text)
        self.assertEqual(info["dispatch"]["status"], "completed")
        dispatch.start(prompt="SLOW job", dispatch_id="d-slow")
        deadline = time.time() + 30
        while time.time() < deadline and registry.get("d-slow").get("status") != "running":
            time.sleep(0.2)
        res = dispatch.cancel("d-slow")
        self.assertEqual(res["status"], "cancelled")

    def test_duplicate_dispatch_id_rejected(self):
        dispatch.start(background=False, prompt="a", dispatch_id="dup")
        with self.assertRaises(dispatch.DispatchError):
            dispatch.start(background=False, prompt="b", dispatch_id="dup")

    def test_legacy_registry_is_read(self):
        (self.codex_home / "codex-worker-dispatches.json").write_text(json.dumps([
            {"dispatch_id": "old-1", "session_id": "", "status": "running", "target_root": "/x",
             "started_at": "2026-01-01T00:00:00Z", "prompt_preview": "legacy"}]), encoding="utf-8")
        self.assertEqual(registry.get("old-1")["host"], "antigravity")


class McpServerTests(Env):
    def rpc(self, *messages):
        inp = io.BytesIO(b"".join((json.dumps(m) + "\n").encode() for m in messages))
        out = io.BytesIO()
        srv = mcp_server.Server(stdin=inp, stdout=out)
        srv.serve()
        deadline = time.time() + 20
        want = {m["id"] for m in messages if "id" in m}
        while time.time() < deadline:
            got = [json.loads(l) for l in out.getvalue().decode().splitlines() if l.strip()]
            if want <= {g.get("id") for g in got}:
                return {g["id"]: g for g in got}
            time.sleep(0.05)
        self.fail("no MCP reply")

    def test_handshake_tools_resources(self):
        fixtures.make_claude(self.claude_home)
        r = self.rpc(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "clientInfo": {"name": "Antigravity"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "resources/read", "params": {"uri": mcp_server.UI_URI}},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "open_monitor", "arguments": {}}},
            {"jsonrpc": "2.0", "id": 5, "method": "nope"},
            {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "get_session", "arguments": {}}},
        )
        self.assertEqual(r[1]["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual(mcp_server._CLIENT["host"], "antigravity")
        tools = {t["name"]: t for t in r[2]["result"]["tools"]}
        self.assertEqual(tools["open_monitor"]["_meta"]["ui"]["resourceUri"], mcp_server.UI_URI)
        self.assertEqual(tools["monitor_poll"]["_meta"]["ui"]["visibility"], ["app"])
        content = r[3]["result"]["contents"][0]
        self.assertEqual(content["mimeType"], "text/html;profile=mcp-app")
        self.assertIn("<html", content["text"])
        res = r[4]["result"]
        self.assertFalse(res["isError"])
        self.assertEqual(res["structuredContent"]["state"]["sessions"][0]["agent"], "claude")
        self.assertEqual(r[5]["error"]["code"], -32601)
        self.assertTrue(r[6]["result"]["isError"])

    def test_unknown_protocol_version_falls_back(self):
        r = self.rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "1999-01-01"}})
        self.assertEqual(r[1]["result"]["protocolVersion"], mcp_server.PROTOCOL_VERSIONS[0])


class HttpTests(Env):
    def test_dashboard_endpoints_and_host_check(self):
        fixtures.make_claude(self.claude_home)
        server = http_server.make_server(0)
        port = server.server_address[1]
        import threading
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            base = f"http://127.0.0.1:{port}"
            with urllib.request.urlopen(base + "/api/health") as r:
                self.assertEqual(json.loads(r.read())["app"], "agent-monitor")
            with urllib.request.urlopen(base + "/api/state?focus=claude:cl-sess-1") as r:
                body = json.loads(r.read())
                self.assertEqual(body["detail"]["key"], "claude:cl-sess-1")
            with urllib.request.urlopen(base + "/") as r:
                self.assertIn(b"Agent Monitor", r.read())
            req = urllib.request.Request(base + "/api/health", headers={"Host": "evil.example:80"})
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req)
            self.assertEqual(ctx.exception.code, 403)
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
