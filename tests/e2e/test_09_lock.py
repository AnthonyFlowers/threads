"""Scenario 9: several processes capture the same session at the same time; the lock keeps every
transcript line in the log exactly once."""
import json
import os
import subprocess
import sys
import time
import unittest

from .harness import THREAD, World, hook_argv


class Lock(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.addCleanup(self.w.close)
        self.s = self.w.session("eeeeeeee-e2e")
        self.s.thread("new", "race")

    def spawn(self, argv, stdin=""):
        p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             env=self.w.env(self.s.sid), cwd=str(self.w.cwd))
        p.stdin.write(stdin.encode())
        p.stdin.close()
        return p

    def hook_stdin(self, event):
        return json.dumps({"session_id": self.s.sid, "transcript_path": str(self.s.transcript),
                           "hook_event_name": event, "cwd": str(self.w.cwd)})

    def race(self, procs):
        for p in procs:
            self.assertEqual(p.wait(timeout=60), 0, p.stderr.read())
            p.stdout.close()
            p.stderr.close()

    def test_parallel_hooks_and_commands(self):
        thread = [sys.executable, str(THREAD)]
        n = 0
        for rnd in range(5):
            for i in range(200):
                self.s.bash(f"echo r{rnd}c{i}", f"out r{rnd}c{i}")
                n += 1
            procs = [self.spawn(hook_argv(ev), self.hook_stdin(ev))
                     for ev in ("Stop", "Stop", "PreCompact", "StopFailure", "Stop", "SessionEnd")]
            procs += [self.spawn(thread + ["note"], f"note {rnd}\n"), self.spawn(thread + ["grep", "r0c0"]),
                      self.spawn(thread + ["note"], f"second note {rnd}\n")]
            self.race(procs)
        log = self.w.log("race")
        for rnd in range(5):
            for i in range(200):
                self.assertEqual(log.count(f"command: echo r{rnd}c{i}\n"), 1, (rnd, i))
                self.assertEqual(log.count(f"\nout r{rnd}c{i}\n"), 1, (rnd, i))
        kinds = [e[3] for e in self.w.entries("race")]
        self.assertEqual((kinds.count("tool_use"), kinds.count("tool_result"), kinds.count("note")), (n, n, 10))
        self.assertEqual(self.s.state()["offset"], len(self.s.transcript.read_bytes().splitlines()))
        self.assertEqual(self.w.errors(), "")
        self.assertEqual(list((self.w.home / ".sessions").glob("*.lock")), [])
        # per session, the entries are in transcript order
        calls = [e[4] for e in self.w.entries("race") if e[3] == "tool_use"]
        self.assertEqual(calls, [f"command: echo r{r}c{i}" for r in range(5) for i in range(200)])

    def test_captures_race_a_writer_that_leaves_half_lines(self):
        import threading
        lines = []
        for i in range(300):
            lines.append(json.dumps(self.s._line("user", {"role": "user", "content": f"live line {i}"})) + "\n")

        def writer():
            with open(self.s.transcript, "a", encoding="utf-8") as f:
                for line in lines:  # each line in two writes: a capture can see half of it
                    f.write(line[:25])
                    f.flush()
                    time.sleep(0.001)
                    f.write(line[25:])
                    f.flush()

        t = threading.Thread(target=writer)
        t.start()
        while t.is_alive():
            self.race([self.spawn(hook_argv("Stop"), self.hook_stdin("Stop")) for _ in range(3)])
        t.join()
        self.s.hook("Stop")
        log = self.w.log("race")
        for i in range(300):
            self.assertEqual(log.count(f"\nlive line {i}\n"), 1, i)
        self.assertNotIn("capture skipped", log)

    def lock(self, age):
        p = self.w.home / ".sessions" / f"{self.s.sid}.lock"
        p.write_text("")
        os.utime(p, (time.time() - age, time.time() - age))
        return p

    def test_a_stale_lock_is_taken_over(self):
        self.s.user("behind a dead lock")
        self.lock(60)
        t = time.time()
        self.s.hook("Stop")
        self.assertLess(time.time() - t, 3)
        self.assertIn("behind a dead lock", self.w.log("race"))

    def test_a_fresh_lock_is_waited_for(self):
        self.s.user("behind a live lock")
        p = self.lock(3)  # stale after about 2 more seconds
        t = time.time()
        self.s.hook("Stop")
        self.assertGreater(time.time() - t, 1.5)
        self.assertLess(time.time() - t, 8)
        self.assertFalse(p.exists())
        self.assertEqual(self.w.log("race").count("behind a live lock"), 1)


if __name__ == "__main__":
    unittest.main()
