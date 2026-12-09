"""Animate the reader's decisions while a dressing fills: zone_logic.h ported line by line.

What is ported (7_firmware/reader_v0_1/zone_logic.h, config.h):
  step_zone()  hysteresis (wet < 100 kOhm, dry > 300 kOhm, in between = no evidence) + 3-scan persistence
  classify()   OK / CHANGE / CHECK / FAULT from the two debounced zones and the fault flag
  scan()       zones are only updated from fault-free scans; FAULT overrides everything
What is assumed (illustrative, NOT measured; E2/E4 will replace them):
  pad 100 mm square, zone C at the centre, zone A on the change line 30 mm out (about 2 cm from the edge),
  wet reading ~10 kOhm and dry ~2 MOhm (calc_readout_report.md: 4.2-15 kOhm wet, >= 1 MOhm dry),
  log-normal noise, one dry glitch on zone A, and a time axis in scans (a wearable would scan about once a minute).

Run from the repository root:
    python 7_firmware/tools/zone_sim.py --check   # check the port against zone_logic_tests.h, run the story
    python 7_firmware/tools/zone_sim.py           # also writes docs/assets/zone_simulation.gif
"""
import argparse
import math
import os
import random
import re

ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
FW = os.path.join(ROOT, "7_firmware", "reader_v0_1")


def _cfg(name):
    src = open(os.path.join(FW, "config.h"), encoding="utf-8").read()
    return float(re.search(rf"\b{name}\s*=\s*([0-9.e]+)", src).group(1))


WET_OHM, DRY_OHM, PERSIST = _cfg("WET_OHM"), _cfg("DRY_OHM"), int(_cfg("PERSIST"))
DRY, WET = 0, 1
OK, CHANGE, CHECK, FAULT = "OK", "CHANGE", "CHECK", "FAULT"


class Zone:
    def __init__(self):
        self.stable, self.pending, self.count = DRY, DRY, 0


def step_zone(z, r, wet_ohm=WET_OHM, dry_ohm=DRY_OHM, persist=PERSIST):
    """zone_logic.h step_zone(), same branches in the same order."""
    raw = WET if r < wet_ohm else (DRY if r > dry_ohm else z.stable)
    if raw == z.stable:
        z.pending, z.count = raw, 0
        return z
    if raw == z.pending:
        z.count += 1
    else:
        z.pending, z.count = raw, 1
    if z.count >= persist:
        z.stable, z.count = raw, 0
    return z


def classify(c, a, fault):
    """zone_logic.h classify()."""
    return FAULT if fault else ((CHANGE if c == WET else CHECK) if a == WET else OK)


def check_against_firmware_tests():
    """Re-run every zone-machine static_assert in zone_logic_tests.h with this port."""
    src = open(os.path.join(FW, "zone_logic_tests.h"), encoding="utf-8").read()
    arrays = {n: [float(x) for x in body.split(",")]
              for n, body in re.findall(r"constexpr double (\w+)\[\] = \{([^}]*)\}", src)}
    runs = re.findall(r"static_assert\(run\((\w+), (\d+)\)\.stable == Wet::(\w+)", src)
    for name, n, want in runs:
        z = Zone()
        for r in arrays[name][:int(n)]:
            step_zone(z, r, 100e3, 300e3, 3)
        assert z.stable == (WET if want == "WET" else DRY), (name, want)
    cls = re.findall(r"static_assert\(classify\(Wet::(\w+), Wet::(\w+), (\w+)\) == State::(\w+)", src)
    for c, a, f, want in cls:
        got = classify(WET if c == "WET" else DRY, WET if a == "WET" else DRY, f == "true")
        assert got == want.upper(), (c, a, f, want, got)
    assert len(runs) == 5 and len(cls) == 5, (len(runs), len(cls))
    return len(runs) + len(cls)


# ---------- the story ----------
PAD = 50.0             # half-width of the pad, mm
R_A = 30.0             # change line radius, mm
WET_R, DRY_R = 10e3, 2e6


def zone_r(dist_mm, rng):
    """Reading of a zone whose nearest wet fluid is dist_mm away (negative = inside the wet area)."""
    w = 1.0 / (1.0 + math.exp(min(dist_mm, 60.0) / 0.8))        # 0 dry -> 1 wet over about 3 mm
    r = math.exp(math.log(DRY_R) * (1 - w) + math.log(WET_R) * w)
    return r * math.exp(rng.gauss(0, 0.12))


def story(seed=3):
    rng = random.Random(seed)
    rows, zc, za = [], Zone(), Zone()
    phases = [("Dressing 1 fills from the wound outward", 46), ("Dressing changed: a fresh, dry pad", 8),
              ("Dressing 2 leaks sideways onto the change line", 26), ("Clamp knocked off the strip", 10)]
    k, glitch = 0, None
    for title, n in phases:
        for i in range(n):
            leak = None
            if title.startswith("Dressing 1"):
                front = -4 + 42 * i / (n - 1)               # centre-out spread, mm (starts dry)
                dc, da = -front, R_A - front
                blob = (0.0, 0.0, max(front, 0.01))
            elif title.startswith("Dressing 2"):
                front = 2 + 16 * i / (n - 1)                # a leak entering at the change line from the side
                leak = (R_A + 12.0, 0.0, front)
                dc, da = math.hypot(leak[0], 0) - front, 12.0 - front
                blob = leak
            elif title.startswith("Clamp"):
                dc, da, blob = 999, 999, (R_A + 12.0, 0.0, 18.0)
            else:
                dc, da, blob = 999, 999, None
            rc, ra = zone_r(dc, rng), zone_r(da, rng)
            if title.startswith("Dressing 1") and glitch == "armed":
                ra, glitch = 1e9, "done"                     # one dry glitch on A right after its first wet reading
            elif ra < WET_OHM and glitch is None:
                glitch = "armed"
            fault = title.startswith("Clamp")                # LOOP_OPEN: the COM loop reads open
            if not fault:
                step_zone(zc, rc)
                step_zone(za, ra)
            st = classify(zc.stable, za.stable, fault)
            rows.append(dict(k=k, phase=title, rc=rc, ra=ra, c=zc.stable, a=za.stable, state=st, blob=blob,
                             fault=fault, a_pending=za.count))
            k += 1
    return rows


def check_story(rows):
    s1 = [r["state"] for r in rows if r["phase"].startswith("Dressing 1")]
    assert s1[0] == OK and s1[-1] == CHANGE and CHECK not in s1, s1
    assert [r["state"] for r in rows if r["phase"].startswith("Dressing changed")][-1] == OK
    s3 = [r["state"] for r in rows if r["phase"].startswith("Dressing 2")]
    assert CHECK in s3 and CHANGE not in s3, s3
    assert all(r["state"] == FAULT for r in rows if r["phase"].startswith("Clamp"))
    # the single glitch on A must not decide anything: A turns wet only after 3 consecutive wet scans
    first_change = next(r["k"] for r in rows if r["state"] == CHANGE)
    wet_run = 0
    for r in rows[:first_change + 1]:
        wet_run = wet_run + 1 if r["ra"] < WET_OHM else 0
    assert wet_run >= PERSIST, wet_run
    glitch = next(r["k"] for r in rows if r["ra"] > 1e8)
    assert any(r["ra"] < WET_OHM for r in rows[:glitch]) and glitch < first_change, (glitch, first_change)
    return {"change_at_scan": first_change,
            "check_at_scan": next(r["k"] for r in rows if r["state"] == CHECK)}


def make_gif(rows, out):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.animation import FuncAnimation, PillowWriter
    from matplotlib.patches import Circle, Rectangle

    col = {OK: "#22c55e", CHANGE: "#f59e0b", CHECK: "#ef4444", FAULT: "#ef4444"}
    plt.style.use("dark_background")
    fig = plt.figure(figsize=(9.6, 4.4), dpi=80)
    ax = fig.add_axes([0.02, 0.1, 0.36, 0.76]); ax.set_aspect("equal"); ax.axis("off")
    ax.set_xlim(-PAD - 4, PAD + 4); ax.set_ylim(-PAD - 4, PAD + 4)
    ax.add_patch(Rectangle((-PAD, -PAD), 2 * PAD, 2 * PAD, fc="#f1f5f9", ec="#94a3b8", lw=1.5))
    ax.add_patch(Circle((0, 0), R_A, fill=False, ec="#64748b", ls="--", lw=1))
    ax.text(0, -R_A - 6, "maker's change line", ha="center", fontsize=7, color="#475569")
    wet = Circle((0, 0), 0.1, fc="#d6a756", alpha=0.75, ec="none"); ax.add_patch(wet)
    ax.add_patch(Rectangle((-2, -3), R_A + 6, 6, fc="#1e293b", ec="none", alpha=0.9))    # strip
    zc_p = Rectangle((-2, -3), 6, 6, fc="#64748b"); za_p = Rectangle((R_A - 3, -3), 6, 6, fc="#64748b")
    ax.add_patch(zc_p); ax.add_patch(za_p)
    ax.text(1, 5, "C", ha="center", fontsize=9, color="#0f172a", fontweight="bold")
    ax.text(R_A, 5, "A", ha="center", fontsize=9, color="#0f172a", fontweight="bold")
    clamp = Rectangle((R_A + 2, -6), 12, 12, fc="#334155", ec="#94a3b8"); ax.add_patch(clamp)

    tr = fig.add_axes([0.45, 0.18, 0.35, 0.64]); tr.set_yscale("log")
    tr.set_xlim(0, len(rows)); tr.set_ylim(3e3, 3e9)
    tr.axhspan(WET_OHM, DRY_OHM, color="#334155", alpha=0.6, lw=0)
    tr.axhline(WET_OHM, color="#94a3b8", lw=0.8, ls=":"); tr.axhline(DRY_OHM, color="#94a3b8", lw=0.8, ls=":")
    tr.text(1, WET_OHM * 0.62, "wet < 100 kΩ", fontsize=7, color="#cbd5e1")
    tr.text(1, DRY_OHM * 1.25, "dry > 300 kΩ", fontsize=7, color="#cbd5e1")
    tr.set_xlabel("scan", fontsize=8); tr.set_ylabel("zone reading (Ω)", fontsize=8); tr.tick_params(labelsize=7)
    lc, = tr.plot([], [], color="#38bdf8", lw=1.4, label="zone C (centre)")
    la, = tr.plot([], [], color="#f472b6", lw=1.4, label="zone A (change line)")
    tr.legend(fontsize=7, loc="upper right", framealpha=0.3)

    lx = fig.add_axes([0.85, 0.1, 0.14, 0.76]); lx.axis("off"); lx.set_xlim(0, 1); lx.set_ylim(0, 1)
    leds = [Circle((0.4, y), 0.09, fc="#1f2937", ec="#475569") for y in (0.8, 0.6, 0.4)]
    for c, name in zip(leds, ("green", "amber", "red")):
        lx.add_patch(c); lx.text(0.55, c.center[1], name, va="center", fontsize=7, color="#94a3b8")
    lx.set_aspect("equal", adjustable="datalim")
    st = lx.text(0.5, 0.15, "", ha="center", fontsize=14, fontweight="bold")
    title = fig.text(0.02, 0.92, "", fontsize=11, color="white")
    fig.text(0.02, 0.02, "Decisions: zone_logic.h ported line by line. Readings, geometry and timing are illustrative.",
             fontsize=7, color="#94a3b8")
    ks = [r["k"] for r in rows]

    def frame(i):
        r = rows[i]
        title.set_text(r["phase"])
        lc.set_data(ks[:i + 1], [x["rc"] for x in rows[:i + 1]])
        la.set_data(ks[:i + 1], [x["ra"] for x in rows[:i + 1]])
        if r["blob"]:
            wet.center, wet.radius = r["blob"][:2], r["blob"][2]
        else:
            wet.radius = 0.01
        zc_p.set_facecolor("#0ea5e9" if r["c"] == WET else "#64748b")
        za_p.set_facecolor("#ec4899" if r["a"] == WET else "#64748b")
        clamp.set_xy((R_A + 2, -6) if not r["fault"] else (R_A + 2, 14))
        on = {OK: 0, CHANGE: 1}.get(r["state"], 2)
        blink_off = r["state"] == CHECK and i % 2
        for j, c in enumerate(leds):
            c.set_facecolor(["#22c55e", "#f59e0b", "#ef4444"][j] if j == on and not blink_off else "#1f2937")
        st.set_text(r["state"]); st.set_color(col[r["state"]])
        return []

    anim = FuncAnimation(fig, frame, frames=len(rows), blit=False)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    anim.save(out, writer=PillowWriter(fps=6))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--check", action="store_true"); a = ap.parse_args()
    n = check_against_firmware_tests()
    rows = story()
    print(f"port matches {n} firmware asserts;", check_story(rows))
    if not a.check:
        out = os.path.join(ROOT, "docs", "assets", "zone_simulation.gif")
        make_gif(rows, out)
        print("wrote", out)
