"""config.CappedLog (2026-12-10, review step 1.4): the hidden hub's console.log used to only grow (4.7 MB). Now it
rolls over to console.log.1 past max_bytes, both when it starts and while the hub runs."""
import config


def test_rolls_over_while_writing_and_keeps_one_old_copy(tmp_path):
    f = tmp_path / "console.log"
    log = config.CappedLog(f, max_bytes=100)
    for i in range(30):
        log.write(f"line {i:02d} ........\n")          # 18 bytes a line
    log.flush()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["console.log", "console.log.1"]
    assert f.stat().st_size <= 100 + 18 and (tmp_path / "console.log.1").stat().st_size <= 100 + 18
    kept = (tmp_path / "console.log.1").read_text(encoding="utf-8") + f.read_text(encoding="utf-8")
    assert "line 29" in kept and "line 00" not in kept   # the newest lines are kept, the oldest dropped


def test_a_big_old_file_is_moved_aside_at_start(tmp_path):
    f = tmp_path / "console.log"
    f.write_text("x" * 500, encoding="utf-8")
    log = config.CappedLog(f, max_bytes=100)
    log.write("fresh\n")
    log.flush()
    assert f.read_text(encoding="utf-8") == "fresh\n"
    assert (tmp_path / "console.log.1").stat().st_size == 500


def test_a_small_old_file_is_appended_to_and_print_works(tmp_path):
    f = tmp_path / "console.log"
    f.write_text("before\n", encoding="utf-8")
    log = config.CappedLog(f, max_bytes=1000)
    print("after", file=log)
    log.flush()
    assert f.read_text(encoding="utf-8") == "before\nafter\n" and not (tmp_path / "console.log.1").exists()
    assert isinstance(log.fileno(), int)                # faulthandler-style callers still get a real file
