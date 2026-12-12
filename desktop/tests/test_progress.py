"""Live progress and time-left for "Fix my PC".

Rakesh, 1 Dec: "update the agent so it show live process of pc cleaning and how much time needed more for
finish everything". A long step must not look like a hang, and a PC switched off mid-clean must not show
"step 9 of 15" for ever.
"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import nd_progress as P  # noqa: E402

AGENT = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                     "endpoint", "networkdoctor-agent.ps1")


class Steps(unittest.TestCase):
    def test_every_step_is_numbered(self):
        self.assertEqual(P.step_of("starting"), (1, len(P.ORDER)))
        self.assertEqual(P.step_of("Updating details"), (len(P.ORDER), len(P.ORDER)))
        self.assertEqual(P.step_of("not a step")[0], 0)

    def test_time_left_shrinks_as_it_goes(self):
        early = P.seconds_left("Temporary files")
        late = P.seconds_left("Flushing DNS")
        self.assertGreater(early, late)
        self.assertGreaterEqual(late, 0)

    def test_time_already_spent_in_the_step_counts(self):
        self.assertLess(P.seconds_left("Windows disk cleanup", in_step=60),
                        P.seconds_left("Windows disk cleanup", in_step=0))

    def test_this_pc_s_own_timings_win_over_the_typical_ones(self):
        slow = P.seconds_left("Emptying Recycle Bin", history={"Emptying Recycle Bin": 600})
        self.assertGreater(slow, P.seconds_left("Emptying Recycle Bin"))

    def test_the_half_hour_step_is_named_not_averaged_away(self):
        self.assertIn("15-30 minutes", P.line("Repairing Windows (this can take 15-30 min)"))

    def test_human_times_are_rounded_not_false(self):
        self.assertEqual(P.human(10), "less than a minute left")
        self.assertEqual(P.human(60), "about a minute left")
        self.assertIn("min left", P.human(400))
        self.assertIn("hours", P.human(7200))
        self.assertEqual(P.human(None), "")


class Reading(unittest.TestCase):
    def test_a_half_written_file_never_breaks_the_page(self):
        self.assertEqual(P.parse("{not json"), {})
        self.assertEqual(P.parse("[1,2]"), {})
        self.assertEqual(P.parse(""), {})

    def test_only_known_fields_survive(self):
        got = P.parse(json.dumps({"pc": "A", "state": "RUNNING", "left": "90", "evil": "rm -rf"}))
        self.assertEqual(got["pc"], "A")
        self.assertEqual(got["left"], 90.0)
        self.assertNotIn("evil", got)

    def test_a_pc_switched_off_mid_clean_says_so(self):
        p = {"pc": "RAHUL", "state": "RUNNING", "label": "Chrome cache", "updated": 1000}
        self.assertIn("no word from the cleaner", P.summary(p, 1600))
        self.assertIn("step", P.summary(p, 1010))

    def test_finished_and_failed_runs_read_plainly(self):
        self.assertIn("finished", P.summary({"pc": "A", "state": "DONE", "note": "freed 900 MB"}, 1))
        self.assertIn("stopped", P.summary({"pc": "A", "state": "FAILED", "note": "disk full"}, 1))
        self.assertEqual(P.summary({}, 1), "")

    def test_read_all_takes_the_newest_per_pc_and_drops_stale_finished_runs(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "prog-A.json"), "w") as f:
                json.dump({"pc": "A", "state": "RUNNING", "label": "Edge cache", "updated": 500}, f)
            with open(os.path.join(d, "prog-B.json"), "w") as f:
                json.dump({"pc": "B", "state": "DONE", "updated": 100}, f)
            fresh = P.read_all([d], now=600)
            self.assertEqual([p["pc"] for p in fresh], ["A", "B"])
            old = P.read_all([d], now=100000)
            self.assertEqual([p["pc"] for p in old], ["A"])      # B's finished run has aged out

    def test_a_missing_folder_is_not_an_error(self):
        self.assertEqual(P.read_all(["/no/such/folder"], now=1), [])


class AgentWritesIt(unittest.TestCase):
    def setUp(self):
        with open(AGENT, encoding="utf-8", errors="replace") as f:
            self.s = f.read()

    def test_the_agent_knows_the_same_steps_in_the_same_order(self):
        plan = self.s[self.s.index("$FixPlan = [ordered]@{"):]
        plan = plan[:plan.index("}")]
        for label in P.ORDER:
            self.assertIn('"%s"' % label, plan)

    def test_it_writes_a_progress_file_the_app_can_collect(self):
        self.assertIn('"prog-" + $pc + ".json"', self.s)
        self.assertIn("(pc|prog|usage)-.+\\.json", self.s)  # included in the upload scan (usage too - Rakesh 12 Dec)

    def test_it_measures_this_run_for_the_next_one(self):
        self.assertIn("fix-times.json", self.s)
        self.assertIn("$FixRun[", self.s)

    def test_the_old_status_line_still_starts_the_same_way(self):
        # fix-launch.cmd reads the first two fields; adding a third must not move them
        self.assertIn('$line = "$state|$label|$note"', self.s)

    def test_usage_json_is_delivered_over_http(self):
        # Rakesh, 12 Dec: "No usage data for GOVIND" though GOVIND reports live. usage-<PC>.json was written only
        # locally/to the dead share and never HTTP-synced, so it never reached the IT PC. It must be in Sync-Http's
        # upload scan alongside pc/prog.
        sync = self.s[self.s.index("function Sync-Http"):self.s.index("function Sync-Http") + 2000]
        self.assertIn("usage", sync)
        self.assertRegex(sync, r"\(pc\|prog\|usage\)")


def load_tests(loader, tests, pattern):
    s = unittest.TestSuite()
    for c in (Steps, Reading, AgentWritesIt):
        s.addTests(loader.loadTestsFromTestCase(c))
    return s


if __name__ == "__main__":
    unittest.main()
