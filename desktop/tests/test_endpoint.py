"""Reading the LeakWatch endpoint agent's USB logs."""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import nd_endpoint as E  # noqa: E402


def _write(folder, name, rows):
    with open(os.path.join(folder, name), "w", encoding="utf-8", newline="") as fh:
        fh.write("time,pc,user,event,detail,drive,size_kb\n")
        for r in rows:
            fh.write(",".join(str(x) for x in r) + "\n")


def test_read_merges_files_and_drops_old(tmp_path):
    now = time.mktime(time.strptime("2026-11-14 16:00:00", "%Y-%m-%d %H:%M:%S"))
    _write(str(tmp_path), "leak-ACC1-202611.csv", [
        ("2026-11-14 10:00:00", "ACC1", "hitesh", "USB_IN", "Removable drive connected", "E:", 0),
        ("2026-11-14 10:01:00", "ACC1", "hitesh", "COPY_TO_USB", '"E:\\clients,list.xlsx"', "E:", 2048),
        ("2026-11-01 09:00:00", "ACC1", "hitesh", "COPY_TO_USB", "old.txt", "E:", 50)])   # >7 days old
    _write(str(tmp_path), "leak-SALES2-202611.csv", [
        ("2026-11-14 11:00:00", "SALES2", "ramesh", "COPY_TO_USB", "deck.pptx", "F:", 1024),
        ("bad line", "x", "x", "x", "x", "x", "x")])
    ev = E.read_events(str(tmp_path), since_days=7, now=now)
    assert [e["time"] for e in ev] == ["2026-11-14 11:00:00", "2026-11-14 10:01:00", "2026-11-14 10:00:00"]
    assert ev[1]["detail"] == "E:\\clients,list.xlsx" and ev[1]["kb"] == 2048   # comma inside quotes kept


def test_summarize_and_alerts(tmp_path):
    now = time.mktime(time.strptime("2026-11-14 16:00:00", "%Y-%m-%d %H:%M:%S"))
    _write(str(tmp_path), "leak-ACC1-202611.csv", [
        ("2026-11-14 10:00:00", "ACC1", "hitesh", "USB_IN", "x", "E:", 0),
        ("2026-11-14 10:01:00", "ACC1", "hitesh", "COPY_TO_USB", "E:\\a.xlsx", "E:", 30720),
        ("2026-11-14 10:02:00", "ACC1", "hitesh", "COPY_TO_USB", "E:\\b.pdf", "E:", 1024)])
    ev = E.read_events(str(tmp_path), now=now)
    s = E.summarize(ev)[0]
    assert s["pc"] == "ACC1" and s["usb_in"] == 1 and s["copies"] == 2 and s["users"] == ["hitesh"]
    al = E.leak_alerts(ev, min_copy_mb=20, who=lambda pc, u: f"{u}-Accounts")
    assert len(al) == 1 and al[0][0] == "critical"
    assert "hitesh-Accounts copied 2 file(s) to USB (31 MB)" == al[0][1]
    assert "a.xlsx" in al[0][2] and "b.pdf" in al[0][2]


def test_empty_and_missing_folder():
    assert E.read_events("/no/such/folder") == []
    assert E.summarize([]) == [] and E.leak_alerts([]) == []


def test_proc_app_native_only():
    assert E.proc_app("WhatsApp.exe") == "WhatsApp"
    assert E.proc_app("AnyDesk.exe") == "AnyDesk"
    assert E.proc_app("TrueImage.exe") == "Acronis Cloud Backup"
    assert E.proc_app("chrome.exe") is None        # a browser keeps its DNS-based website name
    assert E.proc_app("msedge") is None
    assert E.proc_app("unknownthing.exe") is None


def test_read_reports_adds_lan_ip(tmp_path):
    import json
    (tmp_path / "pc-ACC1.json").write_text(json.dumps({
        "hostname": "ACC1", "user": "hitesh", "os": "Windows 11",
        "adapters": [{"mac": "AA-BB-CC-00-00-01", "ip": "8.8.8.8,192.168.0.57", "status": "Up"}],
        "hw": {"model": "OptiPlex"}}), encoding="utf-8")
    (tmp_path / "pc-bad.json").write_text("{not json", encoding="utf-8")
    reps = E.read_reports(str(tmp_path))
    assert len(reps) == 1 and reps[0]["ip"] == "192.168.0.57" and reps[0]["hostname"] == "ACC1"


def test_proc_name_map_newest_wins(tmp_path):
    import time as _t
    now = _t.mktime(_t.strptime("2026-11-14 16:00:00", "%Y-%m-%d %H:%M:%S"))
    with open(tmp_path / "conn-ACC1-202611.csv", "w", encoding="utf-8", newline="") as fh:
        fh.write("time,pc,user,process,local_ip,remote_ip,remote_port\n")
        fh.write("2026-11-14 10:00:00,ACC1,h,chrome.exe,192.168.0.57,142.250.1.1,443\n")   # browser: ignored
        fh.write("2026-11-14 10:01:00,ACC1,h,WhatsApp.exe,192.168.0.57,5.5.5.5,443\n")
        fh.write("2026-11-14 10:05:00,ACC1,h,AnyDesk.exe,192.168.0.57,5.5.5.5,443\n")       # newer: wins
    m = E.proc_name_map(E.read_conns(str(tmp_path), since_days=1, now=now))
    assert m == {("192.168.0.57", "5.5.5.5"): "AnyDesk"}


def test_readers_accept_a_list_of_folders(tmp_path):
    import time as _t
    a = tmp_path / "share"; b = tmp_path / "local"; a.mkdir(); b.mkdir()
    now = _t.mktime(_t.strptime("2026-11-14 16:00:00", "%Y-%m-%d %H:%M:%S"))
    (a / "leak-PC1-202611.csv").write_text(
        "time,pc,user,event,detail,drive,size_kb\n2026-11-14 10:00:00,PC1,u,USB_IN,x,E:,0\n", encoding="utf-8")
    (b / "leak-PC2-202611.csv").write_text(
        "time,pc,user,event,detail,drive,size_kb\n2026-11-14 11:00:00,PC2,u,USB_IN,x,F:,0\n", encoding="utf-8")
    ev = E.read_events([str(a), str(b)], since_days=7, now=now)
    assert {e["pc"] for e in ev} == {"PC1", "PC2"}


def test_reports_dedup_newest_per_pc(tmp_path):
    import json
    import os as _os
    import time as _t
    a = tmp_path / "share"; b = tmp_path / "local"; a.mkdir(); b.mkdir()
    (a / "pc-PC1.json").write_text(json.dumps({"hostname": "PC1", "os": "old",
                                   "adapters": [{"ip": "192.168.0.5"}]}), encoding="utf-8")
    (b / "pc-PC1.json").write_text(json.dumps({"hostname": "PC1", "os": "new",
                                   "adapters": [{"ip": "192.168.0.5"}]}), encoding="utf-8")
    _os.utime(str(b / "pc-PC1.json"), (_t.time() + 10, _t.time() + 10))     # newer
    reps = E.read_reports([str(a), str(b)])
    assert len(reps) == 1 and reps[0]["os"] == "new"


def test_bom_csv_from_powershell(tmp_path):
    import time as _t
    now = _t.mktime(_t.strptime("2026-11-14 16:00:00", "%Y-%m-%d %H:%M:%S"))
    # Windows PowerShell 5.1 Out-File utf8 writes a BOM and CRLF line ends - the readers must still parse it
    for name, body in (("leak-PC1-202611.csv",
                        "time,pc,user,event,detail,drive,size_kb\r\n2026-11-14 10:00:00,PC1,u,USB_IN,x,E:,0\r\n"),
                       ("conn-PC1-202611.csv",
                        "time,pc,user,process,local_ip,remote_ip,remote_port\r\n"
                        "2026-11-14 10:00:00,PC1,u,AnyDesk.exe,192.168.0.9,5.5.5.5,443\r\n")):
        with open(tmp_path / name, "wb") as fh:
            fh.write(b"\xef\xbb\xbf" + body.encode("utf-8"))
    assert len(E.read_events(str(tmp_path), now=now)) == 1
    conns = E.read_conns(str(tmp_path), since_days=7, now=now)
    assert len(conns) == 1 and conns[0]["process"] == "AnyDesk.exe"
    assert E.proc_name_map(conns) == {("192.168.0.9", "5.5.5.5"): "AnyDesk"}


def test_read_auth_and_bruteforce_alerts(tmp_path):
    import time as _t
    now = _t.mktime(_t.strptime("2026-11-14 21:00:00", "%Y-%m-%d %H:%M:%S"))
    with open(tmp_path / "auth-ACC1-202611.csv", "w", encoding="utf-8", newline="") as fh:
        fh.write("time,pc,account,source,logon,fails\n")
        fh.write("2026-11-14 20:50:00,ACC1,Administrator,203.0.113.45,RDP,18\n")   # from internet, RDP
        fh.write("2026-11-14 20:55:00,ACC1,Administrator,203.0.113.45,RDP,12\n")   # same -> 30 total
        fh.write("2026-11-14 20:40:00,ACC1,hitesh,192.168.0.33,network,14\n")       # inside, 14
        fh.write("2026-11-14 20:40:00,ACC1,guest,192.168.0.9,console,3\n")          # too few -> ignored
    ev = E.read_auth(str(tmp_path), since_days=1, now=now)
    assert len(ev) == 4
    al = E.auth_alerts(ev)
    titles = [t for _s, t, _x in al]
    top = al[0]
    assert top[0] == "critical" and "30 failed logins on ACC1" in top[1] and "203.0.113.45" in top[1]
    assert "from the internet" in top[1].lower() or "internet" in top[2].lower()
    inside = [a for a in al if "hitesh" in a[1]][0]
    assert inside[0] == "warning"
    assert not any("guest" in t for t in titles)          # below threshold


def test_is_external():
    assert E._is_external("203.0.113.45") and not E._is_external("192.168.0.5")
    assert not E._is_external("10.0.0.1") and not E._is_external("DESKTOP-ABC") and not E._is_external("")
    assert not E._is_external("this PC / console")


def test_auth_history_internal_external_order_and_naming():
    ev = [{"time": "2026-11-14 20:55:00", "pc": "ACC1", "account": "Administrator", "source": "203.0.113.45",
           "logon": "RDP", "fails": 12},
          {"time": "2026-11-14 20:50:00", "pc": "ACC1", "account": "Administrator", "source": "203.0.113.45",
           "logon": "RDP", "fails": 18},
          {"time": "2026-11-14 20:40:00", "pc": "ACC1", "account": "hitesh", "source": "192.168.0.33",
           "logon": "network", "fails": 6},
          {"time": "2026-11-14 20:30:00", "pc": "ACC1", "account": "admin", "source": "this PC / console",
           "logon": "console", "fails": 2}]
    h = E.auth_history(ev, [{"ip": "192.168.0.33", "ips": ["192.168.0.33"], "name": "SALES-PC"}])
    assert h[0]["scope"] == "external" and h[0]["fails"] == 30        # external grouped + shown first
    scopes = {g["account"]: g["scope"] for g in h}
    assert scopes["hitesh"] == "internal" and scopes["admin"] == "local"
    assert next(g for g in h if g["account"] == "hitesh")["who"] == "SALES-PC"


def test_big_log_reads_only_the_recent_tail_and_matches_a_full_parse(tmp_path):
    """A month of connection rows is ~50 MB; the reader must not parse all of it every 5 minutes (30 Nov: the
    window froze and one CPU core was pegged). Only the tail can be recent - and the result must be identical."""
    import csv
    import time
    import nd_endpoint as EP
    now = time.time()
    p = tmp_path / "conn-PC1-202611.csv"
    with open(p, "w", encoding="utf-8") as f:
        f.write("time,pc,user,process,local_ip,remote_ip,remote_port\n")
        for i in range(40000):                       # ~3 MB, 28 days, oldest first
            t = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - 28 * 86400 + i * 60.48))
            f.write(f'{t},PC1,IT,"chrome",192.168.0.70,142.250.{i % 250}.{i % 200 + 1},443\n')
    cut = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - 86400))
    with open(p, encoding="utf-8-sig", newline="") as fh:
        want = [r["time"] for r in csv.DictReader(fh) if r["time"] >= cut]
    got = EP.read_conns(str(tmp_path), since_days=1, now=now)
    assert [r["time"] for r in got] == sorted(want, reverse=True) and len(got) > 1000
    assert got[0]["process"] == "chrome" and got[0]["pc"] == "PC1"
    parsed = sum(1 for _ in EP._recent_rows(str(p), cut))
    assert parsed < 12000                             # the first ~3 weeks were never parsed
    assert len(EP.read_conns(str(tmp_path), since_days=40, now=now)) == 40000   # asking for all still works


def test_small_and_header_only_logs_still_read(tmp_path):
    import nd_endpoint as EP
    (tmp_path / "conn-A-202611.csv").write_text("time,pc,user,process,local_ip,remote_ip,remote_port\n", "utf-8")
    (tmp_path / "conn-B-202611.csv").write_text("", "utf-8")
    assert EP.read_conns(str(tmp_path), since_days=1) == []



def test_read_usage_prunes_old_history_and_tags_buckets(tmp_path):
    import nd_endpoint as EP, json, datetime
    now = datetime.datetime.now()
    recent = (now - datetime.timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
    old = (now - datetime.timedelta(days=40)).strftime("%Y-%m-%d %H:%M:%S")
    (tmp_path / "usage-HR.json").write_text(json.dumps({
        "pc": "HR", "user": "hr", "at": recent,
        "apps": [{"app": "chrome", "ram_mb": 800, "cpu_s": 120, "mins": 90}],
        "history": [
            {"url": "https://youtube.com/watch?v=x", "title": "v", "visits": 40, "last": recent},
            {"url": "https://mail.google.com/mail", "title": "Gmail", "visits": 9, "last": recent},
            {"url": "https://old.com/", "title": "o", "visits": 1, "last": old},
        ]}), "utf-8")
    rows = EP.read_usage(str(tmp_path), days=30)
    assert len(rows) == 1
    hist = rows[0]["history"]
    assert len(hist) == 2            # 40-day-old entry pruned
    buckets = {h["domain"]: h["bucket"] for h in hist}
    assert buckets["youtube.com"] == "non-work"
    assert buckets["google.com"] == "work"
    assert rows[0]["apps"][0]["app"] == "chrome"


def test_read_usage_one_row_per_pc(tmp_path):
    import nd_endpoint as EP, json
    (tmp_path / "usage-A.json").write_text(json.dumps({"pc": "A", "apps": [], "history": []}), "utf-8")
    rows = EP.read_usage(str(tmp_path), days=30)
    assert [r["pc"] for r in rows] == ["A"]


def test_read_usage_keeps_history_the_user_cleared(tmp_path):
    """9 Dec (Rakesh: 'how will it store history if the user cleared browser history'): the append-only
    histlog CSV on the IT PC is merged in, so sites the user cleared from their browser are still retained."""
    import nd_endpoint as EP, json, datetime
    now = datetime.datetime.now()
    recent = (now - datetime.timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
    y = (now - datetime.timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
    (tmp_path / "usage-HR.json").write_text(json.dumps({
        "pc": "HR", "user": "hr", "at": recent, "apps": [],
        "history": [{"url": "https://github.com/x", "title": "GH", "visits": 2, "last": recent}]}), "utf-8")
    ym = now.strftime("%Y%m")
    (tmp_path / ("histlog-HR-%s.csv" % ym)).write_text(
        "time,pc,user,browser,domain,url,title,visits\n"
        "%s,HR,hr,Chrome,youtube.com,https://youtube.com/w,v,30\n"
        "%s,HR,hr,Chrome,facebook.com,https://facebook.com/f,FB,15\n" % (y, y), "utf-8")
    rows = EP.read_usage(str(tmp_path), days=30)
    doms = sorted(h["domain"] for h in rows[0]["history"])
    assert doms == ["facebook.com", "github.com", "youtube.com"]   # cleared sites still present from the log


def test_read_health_survives_a_corrupt_file(tmp_path):
    """9 Dec: PC-health table went blank with 'too many values to unpack' because ONE corrupt/half-written
    agent file raised and killed the whole read. A bad file must be skipped, the good PCs still shown."""
    import nd_endpoint as EP
    (tmp_path / "health-BAD-202612.csv").write_bytes(b"\x00\xff not,a,valid\x00\n\xfe")
    (tmp_path / "health-GOOD-202612.csv").write_text(
        "time,pc,kind,severity,item,detail\n2026-12-09 14:00:00,GOOD,disk,warning,C:,low\n", "utf-8")
    rows = EP.read_health(str(tmp_path), since_days=3650)
    assert any(r["pc"] == "GOOD" for r in rows)   # the good PC's health still comes through


def test_live_pcs_fresh_uses_newest_file_not_just_pc_json(tmp_path):
    """10 Dec (Rakesh: 'many PCs are live but showing stalled'): pc-*.json is rewritten only every ~30 min, but
    the agent sends conn/health every ~60s. Freshness must use the NEWEST of all the PC's files, so a PC that is
    clearly reporting is 'live', not STALE just because its details file is 30 min old."""
    import nd_endpoint as EP, json, time, os as _os
    now = time.time()
    # pc-json is 25 min old (older than nothing special), but a conn file arrived 20 s ago -> the PC is LIVE.
    (tmp_path / "pc-RAHUL-ACCOUNTS.json").write_text(
        json.dumps({"hostname": "RAHUL-ACCOUNTS", "ip": "192.168.0.83", "agent": "2.6.2"}), "utf-8")
    _os.utime(str(tmp_path / "pc-RAHUL-ACCOUNTS.json"), (now - 1500, now - 1500))
    (tmp_path / "conn-RAHUL-ACCOUNTS-202612.csv").write_text("time,x\n", "utf-8")
    _os.utime(str(tmp_path / "conn-RAHUL-ACCOUNTS-202612.csv"), (now - 20, now - 20))
    rows = {x["pc"]: x for x in EP.live_pcs(str(tmp_path), now=now)}
    assert "RAHUL-ACCOUNTS" in rows    # the hyphenated name is matched, not split into "RAHUL"
    r = rows["RAHUL-ACCOUNTS"]
    assert r["age_s"] == 20            # freshness is the NEWEST file (the 20 s conn), not the 25 min pc-json
    assert r["fresh"] == "live"
    assert not r["stale"]


def test_live_pcs_state_matches_pc_health(tmp_path):
    """9 Dec (Rakesh: 'if PC health has no issues why does Live PCs show Critical?'): Live PCs 'worst' must use
    the same current-problem logic as the PC-health tab, so the two never disagree."""
    import nd_endpoint as EP, nd_pchealth as PH, json, time
    now = time.time()
    recent = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - 3600))
    (tmp_path / "pc-HR.json").write_text(json.dumps({"hostname": "HR", "ip": "192.168.0.29", "agent": "2.5.2"}), "utf-8")
    (tmp_path / "health-HR-202612.csv").write_text(
        "time,pc,kind,severity,item,detail\n" + recent + ",HR,disk_space,critical,C:,only 3% free\n", "utf-8")
    (tmp_path / "pc-OK.json").write_text(json.dumps({"hostname": "OK", "ip": "192.168.0.30", "agent": "2.5.2"}), "utf-8")
    rows = {r["pc"]: r for r in EP.live_pcs(str(tmp_path))}
    assert rows["HR"]["worst"] == "critical"     # has a current problem -> Critical in both
    assert rows["OK"]["worst"] == "ok"           # no problem -> not flagged (PC health is empty for it too)
    issues = {i["pc"] for i in PH.rows_to_issues(EP.read_health(str(tmp_path), since_days=30))}
    assert "HR" in issues and "OK" not in issues  # exactly matches Live PCs


def test_signed_app_breach_does_not_flag_pc_critical(tmp_path):
    """Rakesh, 14 Dec: every PC read Critical/Warning but nothing real was behind it. A rogue/breach finding for a
    SIGNED business app (OfficeClickToRun / OneDrive / WPS) is a false match and must NOT flag the PC red here."""
    import nd_endpoint as EP, json, time, os
    now = time.time()
    ts = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - 3600))
    (tmp_path / "pc-HITESH-STORE.json").write_text(
        json.dumps({"hostname": "HITESH-STORE", "ip": "192.168.0.88", "agent": "2.9.19"}), "utf-8")
    os.utime(tmp_path / "pc-HITESH-STORE.json", (now, now))
    (tmp_path / "health-HITESH-STORE-202612.csv").write_text(
        "time,pc,kind,severity,item,detail\n" + ts +
        ',HITESH-STORE,rogue_program,critical,OfficeClickToRun.exe,'
        '"Possible breach: OfficeClickToRun.exe (score 7) is calling out to the internet"\n', "utf-8")
    rows = {r["pc"].upper(): r for r in EP.live_pcs(str(tmp_path), now=now)}
    assert rows["HITESH-STORE"]["worst"] in ("ok", "note")   # false match -> not Critical
    # but a REAL malware family still flags the PC
    (tmp_path / "health-X-202612.csv").write_text(
        "time,pc,kind,severity,item,detail\n" + ts +
        ',X,rogue_program,critical,find.exe,"BoltDownloader find.exe calling out, confirmed bad"\n', "utf-8")
    (tmp_path / "pc-X.json").write_text(json.dumps({"hostname": "X", "ip": "192.168.0.99", "agent": "2.9.19"}), "utf-8")
    os.utime(tmp_path / "pc-X.json", (now, now))
    rows = {r["pc"].upper(): r for r in EP.live_pcs(str(tmp_path), now=now)}
    assert rows["X"]["worst"] == "critical"                  # a real breach still flags


def test_mass_identical_signal_is_downranked(tmp_path):
    """10 Dec (Rakesh: 160+ identical 'Hidden-code attack: powershell.exe' P1 alerts on every PC at once). The same
    signal on many standalone PCs is an environmental false alarm, not many breaches - live_pcs must mark it
    likely_false and calm the PCs back down from critical."""
    import nd_endpoint as EP, json, time
    now = time.time()
    recent = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - 120))
    pcs = ["RAHUL", "MAYANK", "HITESH", "SUMIT", "MUKESH", "RAJANI", "BRIJESH", "SANDEEP"]
    for p in pcs:
        (tmp_path / f"pc-{p}.json").write_text(json.dumps({"hostname": p, "ip": "192.168.0.1", "agent": "2.7.2"}), "utf-8")
        (tmp_path / f"health-{p}-202612.csv").write_text(
            "time,pc,kind,severity,item,detail\n" + recent + f",{p},fileless,critical,powershell.exe,hidden code\n", "utf-8")
    rows = {r["pc"]: r for r in EP.live_pcs(str(tmp_path))}
    # every PC's fileless finding is now likely_false and no longer keeps the PC critical
    for p in pcs:
        f = next((x for x in rows[p]["findings"] if x["kind"] == "fileless"), None)
        assert f is not None and f["verdict"] == "likely_false", (p, f)
        assert rows[p]["worst"] != "critical"


def test_single_pc_breach_stays_genuine(tmp_path):
    """A real beacon on ONE PC must NOT be down-ranked by the mass rule."""
    import nd_endpoint as EP, json, time
    now = time.time()
    recent = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - 120))
    (tmp_path / "pc-RAHUL.json").write_text(json.dumps({"hostname": "RAHUL", "ip": "192.168.0.70", "agent": "2.7.2"}), "utf-8")
    (tmp_path / "health-RAHUL-202612.csv").write_text(
        "time,pc,kind,severity,item,detail\n" + recent + ",RAHUL,beacon,warning,find.exe,keeps calling the internet beacon phone-home\n", "utf-8")
    rows = {r["pc"]: r for r in EP.live_pcs(str(tmp_path))}
    f = next((x for x in rows["RAHUL"]["findings"] if x["kind"] == "beacon"), None)
    assert f is not None and f.get("verdict") != "likely_false"


def test_fixer_summary_counts_and_patterns(tmp_path):
    """Root-cause fixer summary: mass signal -> false, single beacon -> genuine, fixer track record surfaced."""
    import nd_endpoint as EP, time
    now = time.time()
    rows = []
    for p in ["A", "B", "C", "D", "E", "F"]:
        rows.append({"t": now - 60, "when": "x", "pc": p, "kind": "fileless",
                     "severity": "critical", "item": "powershell.exe", "detail": "hidden"})
    rows.append({"t": now - 90, "when": "y", "pc": "A", "kind": "beacon", "severity": "warning",
                 "item": "find.exe", "detail": "keeps calling the internet beacon phone-home"})
    stats = {"dhcp_full": {"tries": 3, "ok": 3, "undone": 0}}
    hist = [{"at": now - 300, "kind": "dhcp_full", "title": "Widened DHCP", "status": "ok"}]
    d = EP.fixer_summary(rows, hist, stats, now=now)
    sigs = {(s["kind"], s["verdict"]) for s in d["signals"]}
    assert ("fileless", "likely_false") in sigs
    assert ("beacon", "genuine") in sigs
    assert d["false"] == 1 and d["open"] == 1
    assert d["fixer"] and d["fixer"][0]["confidence"] == 100
    assert d["fixer_recent"] and d["fixer_recent"][0]["kind"] == "dhcp_full"

def test_forget_pc_removes_only_that_pcs_files(tmp_path):
    """11 Dec (Rakesh: reset RAHUL's PC and renamed it; the old name still shows). forget_pc clears ONE PC's old
    report files so the stale row disappears, matching the full name on a '-'/'.' boundary so RAHUL-ACCOUNTS is
    never confused with a different RAHUL or RAHUL-NEW."""
    import nd_endpoint as EP
    for f in ("pc-RAHUL-ACCOUNTS-202612.json", "conn-RAHUL-ACCOUNTS-202612.csv", "health-RAHUL-ACCOUNTS-202612.csv",
              "pc-RAHUL-202612.json", "pc-RAHUL-NEW-202612.json"):
        (tmp_path / f).write_text("x", "utf-8")
    n = EP.forget_pc(str(tmp_path), "RAHUL-ACCOUNTS")
    left = sorted(p.name for p in tmp_path.iterdir())
    assert n == 3
    assert "pc-RAHUL-202612.json" in left           # a different, shorter name survives
    assert "pc-RAHUL-NEW-202612.json" in left        # the renamed PC survives
    assert not any("RAHUL-ACCOUNTS" in x.upper() for x in left)


def test_forget_pc_blank_name_is_a_noop(tmp_path):
    import nd_endpoint as EP
    (tmp_path / "pc-X-202612.json").write_text("x", "utf-8")
    assert EP.forget_pc(str(tmp_path), "") == 0
    assert (tmp_path / "pc-X-202612.json").exists()

def test_disk_health_lists_all_pcs_worst_first(tmp_path):
    """11 Dec (Rakesh: show every PC's real disk health % so worn disks can be replaced in one batch). disk_health
    reads hw.disks from each pc-*.json and returns one row per disk, worst (Replace, lowest %) first, with a count
    summary. A PC on an older agent (no hw.disks) is simply skipped."""
    import json, nd_endpoint as EP
    (tmp_path / "pc-STORE.json").write_text(json.dumps({"hostname": "STORE", "hw": {"disks": [
        {"name": "Samsung SSD", "media": "SSD", "size_gb": 240, "health_pct": 15, "wear": 85,
         "read_errors": 3, "smart": "Healthy", "verdict": "Replace"}]}}), "utf-8")
    (tmp_path / "pc-RAKESH-IT.json").write_text(json.dumps({"hostname": "RAKESH-IT", "hw": {"disks": [
        {"name": "WD Blue", "media": "SSD", "size_gb": 500, "health_pct": 95, "wear": 5,
         "read_errors": 0, "smart": "Healthy", "verdict": "Good"}]}}), "utf-8")
    (tmp_path / "pc-OLD.json").write_text(json.dumps({"hostname": "OLD", "hw": {}}), "utf-8")  # old agent, skipped
    r = EP.disk_health(str(tmp_path))
    assert r["summary"] == {"replace": 1, "watch": 0, "good": 1, "total": 2}
    assert r["rows"][0]["pc"] == "STORE"          # worst first
    assert r["rows"][0]["verdict"] == "Replace"
    assert r["rows"][-1]["pc"] == "RAKESH-IT"


def test_last_scan_shows_found_and_fixed(tmp_path):
    import nd_endpoint as EP, time
    now = time.time()
    ts = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now))
    (tmp_path / "health-GOVIND.csv").write_text(
        "time,pc,kind,severity,item,detail\n"
        f"{ts},GOVIND,fullscan,ok,Full scan,done - deep scan complete\n"
        f"{ts},GOVIND,auto_removed,ok,BoltDownloader.exe,removed from everywhere\n"
        f"{ts},GOVIND,rogue_program,warning,evil.exe,calling out\n", "utf-8")
    s = EP.last_scan(str(tmp_path), "GOVIND", now=now)
    assert s["kind"] == "Deep scan"
    assert "deep scan complete" in s["status"]
    assert any("BoltDownloader" in x for x in s["fixed"])
    assert any("evil.exe" in x for x in s["found"])


def test_last_scan_empty_when_no_scan(tmp_path):
    import nd_endpoint as EP, time
    now = time.time()
    ts = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now))
    (tmp_path / "health-HR.csv").write_text(
        f"time,pc,kind,severity,item,detail\n{ts},HR,disk_space,warning,C:,low\n", "utf-8")
    assert EP.last_scan(str(tmp_path), "HR", now=now) == {}
    assert EP.last_scan(str(tmp_path), "NOBODY", now=now) == {}


def test_scan_actions_is_pc_wise_and_compact(tmp_path):
    # Rakesh, 14 Dec: show a PC-wise list of every file the deep scan deleted / quarantined.
    import nd_endpoint as EP, time
    now = time.time()
    ts = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now))
    (tmp_path / "health-RAHUL-ACCOUNTS.csv").write_text(
        "time,pc,kind,severity,item,detail\n"
        f'{ts},RAHUL-ACCOUNTS,deleted,critical,"find.exe  (C:\\ProgramData\\BoltDownloader\\find.exe)",'
        '"deleted - known malware family (a copy is in quarantine so it can be undone)"\n', "utf-8")
    (tmp_path / "health-STORE.csv").write_text(
        "time,pc,kind,severity,item,detail\n"
        f'{ts},STORE,quarantined,warning,"weird.exe  (C:\\Users\\x\\AppData\\weird.exe)",'
        '"quarantined (not deleted, recoverable) - an unsigned program. Keep or remove it from the list."\n', "utf-8")
    res = EP.scan_actions(str(tmp_path), now=now)
    by_pc = {g["pc"]: g for g in res}
    assert by_pc["RAHUL-ACCOUNTS"]["deleted"][0]["name"] == "find.exe"
    assert "BoltDownloader" in by_pc["RAHUL-ACCOUNTS"]["deleted"][0]["path"]
    assert by_pc["STORE"]["quarantined"][0]["name"] == "weird.exe"
    # the reason is trimmed of the parenthetical tail so the row stays short
    assert "a copy is in quarantine" not in by_pc["RAHUL-ACCOUNTS"]["deleted"][0]["reason"]


def test_shot_status_tells_pictures_from_the_log(tmp_path):
    # Rakesh, 14 Dec: 'I can't see screenshots' -> know per PC whether shots and their log arrived.
    import nd_endpoint as EP, os
    pv = tmp_path / EP.PRIVATE_SUBDIR
    pv.mkdir()
    (pv / "shot-GOVIND-20261214-101500.jpg").write_bytes(b"\xff\xd8xx\xff\xd9")
    (pv / "screennames-GOVIND.csv").write_text("epoch,app,title,shot\n1,Chrome,Sheet,shot-GOVIND-20261214-101500.jpg\n", "utf-8")
    # a PC whose log arrived but NO pictures did
    (pv / "screennames-STORE.csv").write_text("epoch,app,title,shot\n1,Chrome,Sheet,shot-STORE-20261214-101500.jpg\n", "utf-8")
    st = {g["pc"]: g for g in EP.shot_status(str(tmp_path))}
    assert st["GOVIND"]["shots"] == 1 and st["GOVIND"]["rows"] == 1
    assert st["STORE"]["shots"] == 0 and st["STORE"]["rows"] == 1   # log but no pictures


def test_fleet_diagnostics_flags_each_pc(tmp_path):
    # Rakesh, 14 Dec: one diagnostics view for every agent. A stale PC and an old-agent PC each get a problem noted.
    import nd_endpoint as EP, time, json
    now = time.time()
    # a fresh, healthy PC on the latest agent
    (tmp_path / "pc-GOVIND.json").write_text(json.dumps({"hostname": "GOVIND", "ip": "192.168.0.5", "agent": "2.9.19"}), "utf-8")
    # an old-agent PC
    (tmp_path / "pc-STORE.json").write_text(json.dumps({"hostname": "STORE", "ip": "192.168.0.6", "agent": "2.9.10"}), "utf-8")
    import os
    # make GOVIND's file fresh, STORE's old (stale)
    os.utime(tmp_path / "pc-GOVIND.json", (now, now))
    os.utime(tmp_path / "pc-STORE.json", (now - 7200, now - 7200))
    diag = {g["pc"].upper(): g for g in EP.fleet_diagnostics(str(tmp_path), now=now, latest_agent="2.9.19")}
    assert diag["STORE"]["agent_old"] is True
    assert any("old" in p.lower() for p in diag["STORE"]["problems"])
    assert diag["STORE"]["stale"] is True
    assert diag["GOVIND"]["reporting"] is True and diag["GOVIND"]["agent_old"] is False


def test_rename_detected_by_shared_mac_even_without_machine_id(tmp_path):
    """A PC renamed while on an OLD agent (no machine_id) leaves an orphan old-name row. The same physical PC keeps
    its network card, so a stale old name sharing a MAC with a fresh new name is flagged renamed_away (Rakesh,
    16 Dec: SUMIT-DESIGN under SUMIT, RAHUL-ACCOUNTS under Rahul)."""
    import json
    import os as _os
    import time as _t
    d = str(tmp_path)
    # live, fresh PC under its new name, sharing MAC AA-...-01 - no machine_id (old-style report)
    (tmp_path / "pc-SUMIT.json").write_text(json.dumps({
        "hostname": "SUMIT", "os": "Windows 11 Pro",
        "adapters": [{"mac": "AA-BB-CC-00-00-01", "ip": "192.168.0.21", "status": "Up"}]}), encoding="utf-8")
    # orphan old name, same card, stale
    (tmp_path / "pc-SUMIT-DESIGN.json").write_text(json.dumps({
        "hostname": "SUMIT-DESIGN", "os": "Windows 11 Pro",
        "adapters": [{"mac": "AA-BB-CC-00-00-01", "ip": "192.168.0.112", "status": "Up"}]}), encoding="utf-8")
    now = _t.time()
    _os.utime(str(tmp_path / "pc-SUMIT.json"), (now, now))                 # fresh
    _os.utime(str(tmp_path / "pc-SUMIT-DESIGN.json"), (now - 7200, now - 7200))  # 2 h stale
    rows = {r["pc"]: r for r in E.live_pcs(d, now=now)}
    assert rows["SUMIT-DESIGN"].get("renamed_away") is True
    assert rows["SUMIT-DESIGN"].get("renamed_to") == "SUMIT"
    assert not rows["SUMIT"].get("renamed_away")   # the live row is never retired


def test_a_merely_offline_pc_is_not_flagged_renamed(tmp_path):
    """A different PC that is simply switched off (its own unique MAC, no fresher twin) must NOT be retired."""
    import json
    import os as _os
    import time as _t
    (tmp_path / "pc-STORE.json").write_text(json.dumps({
        "hostname": "STORE", "os": "Windows 10 Pro",
        "adapters": [{"mac": "DD-EE-FF-00-00-09", "ip": "192.168.0.95", "status": "Up"}]}), encoding="utf-8")
    now = _t.time()
    _os.utime(str(tmp_path / "pc-STORE.json"), (now - 7200, now - 7200))   # offline 2 h, but unique MAC
    rows = {r["pc"]: r for r in E.live_pcs(str(tmp_path), now=now)}
    assert not rows["STORE"].get("renamed_away")


def test_read_user_events_parses_and_filters(tmp_path):
    """The event-driven activity log (events-<PC>-<date>.csv): app/process/download events, newest first, per-PC."""
    import time as _t
    now = _t.time()
    e1 = int(now - 10)
    e2 = int(now - 20)
    old = int(now - 40 * 86400)   # older than the default 7-day window
    (tmp_path / "events-HR-20261216.csv").write_text(
        "epoch,kind,what,detail\n"
        f"{e2},app,chrome,Instagram - Google Chrome\n"
        f"{e1},download,movie.mkv,downloaded (700000 KB): C:\\Users\\hr\\Downloads\\movie.mkv\n"
        f"{old},app,oldthing,should be filtered out\n", encoding="utf-8")
    (tmp_path / "events-SUMIT-20261216.csv").write_text(
        "epoch,kind,what,detail\n"
        f"{e1},process,setup.exe,a program started\n", encoding="utf-8")
    allev = E.read_user_events(str(tmp_path), now=now)
    kinds = [(x["pc"], x["kind"], x["what"]) for x in allev]
    assert ("HR", "download", "movie.mkv") in kinds
    assert ("HR", "app", "chrome") in kinds
    assert ("SUMIT", "process", "setup.exe") in kinds
    assert all(x["what"] != "oldthing" for x in allev)        # old row filtered by the day window
    assert allev[0]["epoch"] >= allev[-1]["epoch"]            # newest first
    # per-PC filter
    hr = E.read_user_events(str(tmp_path), pc="hr", now=now)
    assert {x["pc"] for x in hr} == {"HR"}


def test_shot_status_pc_name(tmp_path):
    """shot_status must attribute shots AND screennames to the right PC, even a hyphenated name, and must NOT invent
    a phantom 'PC-202612' from the month suffix (Rakesh, 17 Dec: screenshots/history blank for everyone)."""
    priv = os.path.join(str(tmp_path), "private")
    os.makedirs(priv)
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    with open(os.path.join(priv, "shot-RAHUL-ACCOUNTS-20261217-120000.jpg"), "wb") as fh:
        fh.write(b"J" * 40)
    with open(os.path.join(priv, "screennames-RAHUL-ACCOUNTS-202612.csv"), "w") as fh:
        fh.write("time,app,title\n%s,chrome,Google\n" % now)
    rows = E.shot_status(str(tmp_path))
    pcs = {r["pc"] for r in rows}
    assert "RAHUL-ACCOUNTS" in pcs
    assert "RAHUL-ACCOUNTS-202612" not in pcs          # no phantom PC from the month suffix
    r = next(r for r in rows if r["pc"] == "RAHUL-ACCOUNTS")
    assert r["shots"] == 1
    assert r["rows"] >= 1                               # screennames counted on the SAME PC
