"""11 Dec: alerts must fire only on confirmed problems, not on one sample (nd_confirm)."""
import nd_confirm as CF
import nd_monitor as M
import nd_pchealth as PH


def test_arp_spoof_needs_several_claims_over_time():
    rec = {}
    # a burst of 5 gratuitous ARPs in one second (second router port / VRRP / AP) is not an attack
    assert [CF.arp_spoof_step(rec, 100 + i * 0.2) for i in range(5)] == [None] * 5
    # still claiming 10 s later -> confirmed, once
    assert CF.arp_spoof_step(rec, 111) == "confirmed"
    assert CF.arp_spoof_step(rec, 112) is None
    for i in range(42):
        CF.arp_spoof_step(rec, 113 + i)
    assert rec["n"] == 50 - 1
    assert CF.arp_spoof_step(rec, 200) == "again"


def test_single_arp_claim_never_alerts():
    rec = {}
    assert CF.arp_spoof_step(rec, 0) is None


def test_scan_spike_must_last_a_minute():
    rec = {}
    assert CF.scan_step(rec, 5, 0) is None
    assert CF.scan_step(rec, 30, 10) is None        # spike starts
    assert CF.scan_step(rec, 30, 40) is None        # only 30 s
    assert CF.scan_step(rec, 30, 75) == "lateral"   # lasted > 60 s
    assert CF.scan_step(rec, 30, 200) is None       # once per spike
    assert CF.scan_step(rec, 3, 210) is None        # ends, re-arms
    assert CF.scan_step(rec, 45, 220) is None
    assert CF.scan_step(rec, 45, 290) == "port_scan"


def test_one_snapshot_spike_does_not_alert():
    rec = {}
    CF.scan_step(rec, 2, 0)
    assert CF.scan_step(rec, 30, 10) is None
    assert CF.scan_step(rec, 2, 20) is None         # gone again
    assert CF.scan_step(rec, 2, 100) is None


def test_busy_server_from_the_first_sample_is_not_a_spike():
    rec = {}
    for t in range(0, 600, 30):
        assert CF.scan_step(rec, 35, t) is None


def test_nvr_pulling_cameras_is_not_a_scan():
    cam = "CCTV cameras / DVR / NVR"
    cats = {f"10.0.0.{i}": cam for i in range(1, 30)}
    cats["10.0.0.50"] = "Computers / laptops"
    hosts = set(cats)
    assert CF.scan_hosts(cam, hosts, cats.get) == {"10.0.0.50"}
    assert CF.scan_hosts("Computers / laptops", hosts, cats.get) == hosts


def test_router_log_loop_only_on_real_loop_phrases():
    assert M.parse_router_line("ether3 excessive broadcasts/multicasts, probably a loop")[0] == "loop"
    assert M.parse_router_line("ether2: bridge RX looped packet - MAC 00:11 -> ...")[0] == "loop"
    assert M.parse_router_line("loop protect: disabling ether4 for 5min, loop detected")[0] == "loop"
    for line in ("script error: executing script from scheduler failed, please check it manually (loop)",
                 "user admin logged in, changed loop-protect settings",
                 "netwatch: host down, loop count 3"):
        r = M.parse_router_line(line)
        assert not r or r[0] != "loop", line


def test_breach_push_only_for_genuine():
    assert CF.breach_push_ok("genuine")
    assert not CF.breach_push_ok("check")
    assert not CF.breach_push_ok("likely_false")
    # a bare repeating address is a lead, so it does not buzz the phone as a breach
    v = PH.judge_alert("beacon", "103.21.9.4", "this PC keeps connecting to the same outside address (103.21.9.4)")
    assert v["verdict"] == "check"


def test_camera_night_baseline():
    assert CF.camera_baseline_key(22) == "base_n"
    assert CF.camera_baseline_key(3) == "base_n"
    assert CF.camera_baseline_key(12) == "base"
