"""Headless --capture: a fake scope server streams a header plus synthetic 12-bit frames (split at
odd byte boundaries); capture_main must record them all, write the "save NPZ" layout that
load_capture reads back, and fail when nothing arrives. Also checks the GUI stack stays unimported.
Run directly:

    python tests/test_capture_headless.py
"""
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import types

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

import numpy as np
import adcscope as fs

HEAD = b"###ScopeHead:@host=bench-1,0$vin=u12,1$iout=u12,###ENDHEAD\n"


def pack12(cid, val):
    return bytes([((cid & 0x07) << 1) | ((val & 0x0F) << 4), (val >> 4) & 0xFF])


def _server(payload_chunks, hold=0.0):
    """One-shot TCP server sending `payload_chunks`; returns its port."""
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)

    def run():
        c, _ = srv.accept()
        for ch in payload_chunks:
            c.sendall(ch)
            time.sleep(0.02)
        time.sleep(hold)
        c.close()
        srv.close()
    threading.Thread(target=run, daemon=True).start()
    return srv.getsockname()[1]


def _args(port, out, secs=1.0, match=None):
    return types.SimpleNamespace(capture=secs, out=out, ip="127.0.0.1", port=port, match=match,
                                 rate=2000, median=False)


def test_capture_roundtrip():
    vin = [(i * 37) % 4096 for i in range(500)]
    iout = [(i * 11) % 4096 for i in range(250)]
    stream = b"".join(pack12(0, v) + (pack12(1, iout[i // 2]) if i % 2 == 0 else b"")
                      for i, v in enumerate(vin))
    data = HEAD + stream
    chunks = [data[i:i + 333] for i in range(0, len(data), 333)]     # odd sizes split samples
    out = tempfile.mkdtemp()
    rc = fs.capture_main(_args(_server(chunks), out, secs=1.5))
    assert rc == 0, rc
    files = sorted(f for f in os.listdir(out) if f.endswith(".npz"))
    assert [f.split("_")[0] for f in files] == ["iout", "vin"], files
    assert os.path.exists(os.path.join(out, "view.json"))
    got = {f.split("_")[0]: np.load(os.path.join(out, f))["v"].tolist() for f in files}
    assert got["vin"] == vin and got["iout"] == iout
    st = fs.ScopeState(_args(0, None))
    fs.load_capture(st, out)
    assert sorted(c.name for c in st.channel_list()) == ["iout", "vin"]
    print("PASS capture round-trip + load_capture")


def test_capture_no_data_fails():
    out = tempfile.mkdtemp()
    rc = fs.capture_main(_args(_server([HEAD]), out, secs=0.5))
    assert rc != 0, "header only, no samples: must fail"
    print("PASS no samples -> non-zero exit")


def test_capture_wrong_host_fails():
    out = tempfile.mkdtemp()
    rc = fs.capture_main(_args(_server([HEAD + pack12(0, 1)], hold=1), out, secs=0.5, match="fry"))
    assert rc != 0
    print("PASS hostname mismatch -> non-zero exit")


def test_no_gui_import():
    code = ("import sys; sys.path.insert(0, %r); import adcscope; "
            "bad = [m for m in ('fastplotlib', 'imgui_bundle', 'pygfx') if m in sys.modules]; "
            "sys.exit(1 if bad else 0)" % _ROOT)
    assert subprocess.run([sys.executable, "-c", code]).returncode == 0, "GUI imported at module load"
    print("PASS no GUI import")


if __name__ == "__main__":
    fails = 0
    for fn in [v for k, v in sorted(globals().items()) if k.startswith("test_")]:
        try:
            fn()
        except AssertionError as e:
            fails += 1
            print(f"FAIL {fn.__name__}: {e}")
    sys.exit(1 if fails else 0)
