import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import nd_core as c


def test_category_counts_splits_nvr_from_cameras():
    # cameras and NVR/DVR must be counted separately, exactly like the top summary bar, so the Home card
    # never disagrees with it (Rakesh, 24 Nov).
    devs = [{"category": c.CAT_CAM}, {"category": c.CAT_CAM},
            {"category": c.CAT_CAM, "kind": "nvr"}, {"category": c.CAT_CAM, "name": "Main DVR"}]
    out = c.category_counts(devs)
    assert out.get("CCTV cameras") == 2
    assert out.get("DVR / NVR recorders") == 2


def test_category_counts_plain_cameras_only():
    devs = [{"category": c.CAT_CAM}, {"category": c.CAT_CAM}, {"category": c.CAT_CAM}]
    assert c.category_counts(devs) == {"CCTV cameras": 3}


def test_display_group_splits_cameras_and_recorders():
    import nd_core as c
    assert c.display_group({"category": c.CAT_CAM, "kind": "nvr"}) == c.GROUP_NVR
    assert c.display_group({"category": c.CAT_CAM, "kind": "camera"}) == c.GROUP_CAM
    assert c.display_group({"category": c.CAT_NET}) == c.GROUP_NET
    assert c.display_group({"category": c.CAT_ROUTER}) == c.GROUP_ROUTER
    assert c.display_group({"category": c.CAT_PC}) == c.GROUP_PC
    # recorders and cameras are different groups, and both sit in GROUP_ORDER with NVR before cameras
    assert c.GROUP_ORDER.index(c.GROUP_NVR) < c.GROUP_ORDER.index(c.GROUP_CAM)


def test_device_list_groups_by_display_group():
    src = open("NetworkDoctor.py", encoding="utf-8").read()
    assert "core.display_group(d)" in src
    assert "for g in core.GROUP_ORDER" in src
