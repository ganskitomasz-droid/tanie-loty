"""Sprawdzenie na żywo wybranych tras w dowolnym okresie (np. marzec), bez pełnego wyszukiwania.

Wywoływane z query.py, gdy plik zapytania ma "analysis": "probe":
  {"routes": [["WMI","STN"], ["WAW","LTN"]], "from": "2027-03-01", "to": "2027-03-31",
   "nights": [2,4], "home": ["WAW","WMI"], "limit": 30}
Każda trasa sprawdzana w obie strony (Ryanair i Wizz Air), wynik: najtańsze kombinacje
oraz najtańszy wyjazd w każdym tygodniu.
"""
from __future__ import annotations

import datetime as dt

from .fx import Fx
from .http import Http
from .providers import month_starts
from .providers.ryanair import Ryanair
from .providers.wizzair import WizzAir


def run(q: dict) -> list[str]:
    start, end = dt.date.fromisoformat(q["from"]), dt.date.fromisoformat(q["to"])
    end_ret = end + dt.timedelta(days=max(q.get("nights", [2, 4])))
    http = Http()
    fx = Fx(http)
    fr, wz = Ryanair(http, fx), WizzAir(http, fx)
    wz._init_api()
    fares = []
    if q.get("from_any"):
        return _from_any(q, fr, wz, start, end, http)
    if q.get("base"):
        return _base(q, fr, wz, http)
    if q.get("to_home"):
        return _to_home(q, fr, wz, start, end, http)
    for o, d in q["routes"]:
        for m in month_starts(start, end_ret):
            fares += fr.month_fares(o, d, m, start, end_ret)
            fares += fr.month_fares(d, o, m, start, end_ret)
        fares += wz.timetable(o, d, start, end_ret)
    home = set(q.get("home", ["WAW", "WMI"]))
    if q.get("via"):
        return _via(fares, q, home, end, http)
    if q.get("one_way"):
        days = ["pn", "wt", "śr", "cz", "pt", "sb", "nd"]
        ow = sorted([f for f in fares if f.origin in home and start.isoformat() <= f.date <= end.isoformat()],
                    key=lambda f: (f.dest, f.date, f.price))
        lines = [f"W JEDNĄ STRONĘ (cen {len(ow)}):"]
        seen = set()
        for f in ow:
            k = (f.carrier, f.origin, f.dest, f.date, f.time)
            if k in seen:
                continue
            seen.add(k)
            lines.append(f"{f.dest}: {days[dt.date.fromisoformat(f.date).weekday()]} {f.date} {f.carrier} {f.origin}→{f.dest} "
                         f"{f.time or '?'}→{f.arr_time or '?'} {round(f.price)} zł")
        return lines
    outs = [f for f in fares if f.origin in home and f.date <= end.isoformat()]
    rets = [f for f in fares if f.dest in home]
    n0, n1 = q.get("nights", [2, 4])
    combos = []
    for a in outs:
        for b in rets:
            if b.origin != a.dest and not q.get("any_return_airport"):
                continue
            if q.get("ret_latest") and b.date > q["ret_latest"]:
                continue
            n = (dt.date.fromisoformat(b.date) - dt.date.fromisoformat(a.arr_date or a.date)).days
            if n0 <= n <= n1:
                combos.append((round(a.price + b.price), n, a, b))
    combos.sort(key=lambda c: c[0])
    days = ["pn", "wt", "śr", "cz", "pt", "sb", "nd"]
    fmt = lambda f: (f"{f.carrier} {f.origin}→{f.dest} {days[dt.date.fromisoformat(f.date).weekday()]} {f.date} "
                     f"{f.time or '?'}→{f.arr_time or '?'} {round(f.price)} zł")
    lines = [f"Ceny: {len(fares)}, kombinacji: {len(combos)} (HTTP: {http.summary()})", "NAJTAŃSZE:"]
    lines += [f"{c[0]} zł | {c[1]} n. | {fmt(c[2])} | {fmt(c[3])}" for c in combos[: q.get("limit", 25)]]
    lines.append("NAJTAŃSZY WYJAZD W KAŻDYM TYGODNIU (wg daty wylotu):")
    best = {}
    for c in combos:
        wk = dt.date.fromisoformat(c[2].date).isocalendar()[1]
        if wk not in best:
            best[wk] = c
    for wk in sorted(best):
        c = best[wk]
        lines.append(f"tydz. {wk}: {c[0]} zł | {c[1]} n. | {fmt(c[2])} | {fmt(c[3])}")
    if q.get("per_dest"):
        lines.append("NAJTAŃSZE NA KIERUNEK (top 3):")
        seen = {}
        for c in combos:
            k = c[2].dest
            if seen.get(k, 0) < q.get("per_dest_n", 3):
                seen[k] = seen.get(k, 0) + 1
                lines.append(f"{k}: {c[0]} zł | {c[1]} n. | {fmt(c[2])} | {fmt(c[3])}")
    if q.get("by_carrier"):
        lines += _by_carrier(fares, home, combos, fmt)
    return lines


def _by_carrier(fares, home, combos, fmt) -> list[str]:
    """Porównanie przewoźników: ceny w jedną stronę per kierunek i miesiąc + najtańszy powrót tą samą linią."""
    import statistics
    out = ["PORÓWNANIE PRZEWOŹNIKÓW (w jedną stronę, zł):"]
    groups = {}
    for f in fares:
        kier = "tam" if f.origin in home else "powrót"
        groups.setdefault((f.carrier, f"{f.origin}-{f.dest}", f.date[:7]), []).append(f.price)
    for (c, r, m), ps in sorted(groups.items()):
        out.append(f"{c} {r} {m}: dni {len(ps)}, min {round(min(ps))}, mediana {round(statistics.median(ps))}")
    out.append("NAJTAŃSZE TAM-I-Z-POWROTEM TĄ SAMĄ LINIĄ:")
    for c in sorted({f.carrier for f in fares}):
        same = [x for x in combos if x[2].carrier == c and x[3].carrier == c]
        if same:
            x = same[0]
            out.append(f"{c}: {x[0]} zł | {x[1]} n. | {fmt(x[2])} | {fmt(x[3])}")
            meds = statistics.median([x[0] for x in same])
            out.append(f"{c}: mediana kombinacji {round(meds)} zł z {len(same)}")
    return out


def _dtm(date, time, add_h=0.0):
    t = time or "12:00"
    return dt.datetime.fromisoformat(f"{date}T{t}") + dt.timedelta(hours=add_h)


def _arr(f, est_h):
    if f.arr_time:
        return _dtm(f.arr_date or f.date, f.arr_time)
    return _dtm(f.date, f.time, est_h)


def _via(fares, q, home, end, http) -> list[str]:
    """Połączenia z przesiadką (osobne bilety): dom→hub→cel i cel→hub→dom, min. przesiadka, max 24 h."""
    hubs, dests = set(q["via"]), set(q["dests"])
    min_h, max_h, est = q.get("min_connect_h", 2.5), q.get("max_connect_h", 24), q.get("est_flight_h", 4)
    n0, n1 = q.get("nights", [5, 9])
    ret_latest = q.get("ret_latest")
    days = ["pn", "wt", "śr", "cz", "pt", "sb", "nd"]
    fmt = lambda f: (f"{f.carrier} {f.origin}→{f.dest} {days[dt.date.fromisoformat(f.date).weekday()]} {f.date} "
                     f"{f.time or '?'}→{f.arr_time or '?'} {round(f.price)} zł")

    def chains(src_ok, mid_ok, dst_ok, first_before=None):
        a_list = [f for f in fares if src_ok(f.origin) and mid_ok(f.dest)]
        b_list = [f for f in fares if mid_ok(f.origin) and dst_ok(f.dest)]
        out = []
        for a in a_list:
            arr = _arr(a, est)
            for b in b_list:
                if b.origin != a.dest:
                    continue
                gap = (_dtm(b.date, b.time) - arr).total_seconds() / 3600
                if min_h <= gap <= max_h:
                    out.append((a.price + b.price, a, b))
        return out

    direct_out = [(f.price, f, None) for f in fares if f.origin in home and f.dest in dests]
    direct_ret = [(f.price, f, None) for f in fares if f.origin in dests and f.dest in home]
    outs = direct_out + chains(lambda x: x in home, lambda x: x in hubs, lambda x: x in dests)
    rets = direct_ret + chains(lambda x: x in dests, lambda x: x in hubs, lambda x: x in home)
    outs = [o for o in outs if o[1].date <= end.isoformat()]
    best = {}
    for po, a1, a2 in outs:
        last_out = a2 or a1
        dest = last_out.dest
        arr_dest = (_arr(last_out, est)).date()
        for pr, b1, b2 in rets:
            if b1.origin != dest:
                continue
            last_ret = b2 or b1
            if ret_latest and last_ret.date > ret_latest:
                continue
            n = (dt.date.fromisoformat(b1.date) - arr_dest).days
            if not (n0 <= n <= n1):
                continue
            tot = round(po + pr)
            best.setdefault(dest, []).append((tot, n, [x for x in (a1, a2, b1, b2) if x]))
    lines = [f"VIA: cen {len(fares)} (HTTP: {http.summary()})", "NAJTAŃSZE NA KIERUNEK (z przesiadką lub bez, osobne bilety):"]
    for dest, lst in sorted(best.items(), key=lambda kv: min(x[0] for x in kv[1])):
        lst.sort(key=lambda x: x[0])
        seen = set()
        k = 0
        for tot, n, legs in lst:
            sig = tuple((l.origin, l.dest, l.date) for l in legs)
            if sig in seen:
                continue
            seen.add(sig)
            lines.append(f"{dest}: {tot} zł | {n} n. | " + " + ".join(fmt(l) for l in legs))
            k += 1
            if k >= q.get("per_dest_n", 3):
                break
    return lines


def _from_any(q, fr, wz, start, end, http) -> list[str]:
    """Najtańsze loty w jedną stronę z jednego lotniska do wszystkich kierunków (Ryanair + Wizz Air)."""
    o = q["from_any"]
    days = ["pn", "wt", "śr", "cz", "pt", "sb", "nd"]
    try:
        ap = fr.airports()
    except Exception:
        ap = {}
    dests = set(fr.destinations(o, start, end).keys())
    try:
        _, net = wz.network()
        wz_dests = set(net.get(o, set()))
    except Exception:
        wz_dests = set()
    fares = []
    for d in sorted(dests):
        for m in month_starts(start, end):
            fares += fr.month_fares(o, d, m, start, end)
    for d in sorted(wz_dests):
        fares += [f for f in wz.timetable(o, d, start, end) if f.origin == o]
    best = {}
    for f in fares:
        if f.origin != o or not (start.isoformat() <= f.date <= end.isoformat()):
            continue
        if f.dest not in best or f.price < best[f.dest].price:
            best[f.dest] = f
    lines = [f"Z {o}: kierunków Ryanair {len(dests)}, Wizz {len(wz_dests)}, cen {len(fares)} (HTTP: {http.summary()})"]
    for f in sorted(best.values(), key=lambda f: f.price)[: q.get("limit", 60)]:
        a = ap.get(f.dest)
        place = f"{a.city or a.name}, {a.country}" if a else f.dest
        lines.append(f"{round(f.price)} zł | {f.dest} {place} | {days[dt.date.fromisoformat(f.date).weekday()]} {f.date} "
                     f"{f.time or '?'}→{f.arr_time or '?'} {f.carrier}")
    return lines


def _base(q, fr, wz, http) -> list[str]:
    """Z bazy (np. AGP): (1) mini-wypady tam i z powrotem, (2) przelot do miasta X i dalej do Polski po 1–2 nocach."""
    b = q["base"]
    days = ["pn", "wt", "śr", "cz", "pt", "sb", "nd"]
    D = dt.date.fromisoformat
    ap = {}
    try:
        ap = fr.airports()
    except Exception:
        pass
    name = lambda c: (f"{ap[c].city or ap[c].name}" if c in ap else c)
    fmt = lambda f: (f"{f.carrier} {f.origin}→{f.dest} {days[D(f.date).weekday()]} {f.date} "
                     f"{f.time or '?'}→{f.arr_time or '?'} {round(f.price)} zł")
    m0, m1 = D(q["mini_from"]), D(q["mini_to"])
    s0, s1 = D(q["stop_out"]), D(q["home_by"])
    home = set(q["home"])
    lo, hi = min(m0, s0), max(m1, s1)
    bd = set(fr.destinations(b, lo, hi).keys())
    try:
        _, net = wz.network()
    except Exception:
        net = {}
    wb = set(net.get(b, set()))
    hd = set()
    for h in home:
        hd |= set(fr.destinations(h, lo, hi).keys()) | set(net.get(h, set()))
    fares = []
    for d in sorted(bd):
        for m in month_starts(lo, hi):
            fares += fr.month_fares(b, d, m, lo, hi)
            fares += fr.month_fares(d, b, m, lo, hi)
    for d in sorted(wb):
        fares += wz.timetable(b, d, lo, hi)
    hubs = (bd | wb) & hd
    for x in sorted(hubs):
        for h in home:
            for m in month_starts(s0, s1):
                fares += fr.month_fares(x, h, m, s0, s1)
            if h in net and x in net.get(h, set()):
                fares += [f for f in wz.timetable(x, h, s0, s1) if f.dest == h]
    out = [f"BAZA {b}: kierunków {len(bd | wb)}, z przesiadką do domu możliwych {len(hubs)}, cen {len(fares)} (HTTP: {http.summary()})"]
    # (1) mini-wypady
    n0, n1 = q.get("mini_nights", [1, 3])
    go = [f for f in fares if f.origin == b and m0.isoformat() <= f.date <= m1.isoformat()]
    back = [f for f in fares if f.dest == b and m0.isoformat() <= f.date <= m1.isoformat()]
    best = {}
    for a in go:
        for r in back:
            if r.origin != a.dest:
                continue
            n = (D(r.date) - D(a.arr_date or a.date)).days
            if n0 <= n <= n1:
                t = round(a.price + r.price)
                if a.dest not in best or t < best[a.dest][0]:
                    best[a.dest] = (t, n, a, r)
    out.append(f"MINI-WYPADY z {b} ({m0}–{m1}, {n0}–{n1} nocy), tam i z powrotem / os.:")
    for t, n, a, r in sorted(best.values(), key=lambda x: x[0])[: q.get("limit", 25)]:
        out.append(f"{t} zł | {a.dest} {name(a.dest)} | {n} n. | {fmt(a)} | {fmt(r)}")
    # (2) przystanek po drodze do domu
    legs1 = [f for f in fares if f.origin == b and f.date == s0.isoformat()]
    legs2 = [f for f in fares if f.dest in home and s0.isoformat() < f.date <= s1.isoformat()]
    sb = {}
    for a in legs1:
        for c in legs2:
            if c.origin != a.dest:
                continue
            gap = (_dtm(c.date, c.time) - _arr(a, 3)).total_seconds() / 3600
            if gap < q.get("min_stop_h", 16):
                continue
            t = round(a.price + c.price)
            k = a.dest
            sb.setdefault(k, []).append((t, a, c))
    out.append(f"PRZYSTANEK: {b} {s0} → miasto X → dom ({', '.join(sorted(home))}) do {s1}, / os.:")
    rows = []
    for k, lst in sb.items():
        lst.sort(key=lambda x: x[0])
        rows += lst[:2]
    for t, a, c in sorted(rows, key=lambda x: x[0])[: q.get("limit", 25)]:
        out.append(f"{t} zł | przez {a.dest} {name(a.dest)} | {fmt(a)} | {fmt(c)}")
    return out


def _to_home(q, fr, wz, start, end, http) -> list[str]:
    """Najtańsze loty do domu (np. WAW/WMI) ze wszystkich lotnisk w wybranych krajach w podanych dniach."""
    home = q["to_home"]
    countries = set(c.lower() for c in q.get("countries", []))
    days = ["pn", "wt", "śr", "cz", "pt", "sb", "nd"]
    ap = {}
    try:
        ap = fr.airports()
    except Exception:
        pass
    ok = lambda c: (not countries) or (c in ap and (getattr(ap[c], "cc", "") or "").lower() in countries)
    try:
        _, net = wz.network()
    except Exception:
        net = {}
    fares = []
    for h in home:
        rd = [d for d in fr.destinations(h, start, end).keys() if ok(d)]
        for o in rd:
            for m in month_starts(start, end):
                fares += [f for f in fr.month_fares(o, h, m, start, end) if f.dest == h]
        for o in sorted(x for x in net.get(h, set()) if ok(x)):
            fares += [f for f in wz.timetable(o, h, start, end) if f.dest == h]
    fares = [f for f in fares if start.isoformat() <= f.date <= end.isoformat()]
    if q.get("dep_after"):
        fares = [f for f in fares if (f.time or "99:99") >= q["dep_after"]]
    fares.sort(key=lambda f: f.price)
    lines = [f"DO DOMU {','.join(home)} {start}–{end}: cen {len(fares)} (HTTP: {http.summary()})"]
    seen = {}
    for f in fares:
        k = f.origin
        if seen.get(k, 0) >= q.get("per_origin", 2):
            continue
        seen[k] = seen.get(k, 0) + 1
        a = ap.get(f.origin)
        place = f"{a.city or a.name}, {a.country}" if a else f.origin
        lines.append(f"{round(f.price)} zł | {f.origin} {place} | {days[dt.date.fromisoformat(f.date).weekday()]} {f.date} "
                     f"{f.time or '?'}→{f.arr_time or '?'} {f.carrier} →{f.dest}")
        if len(lines) > q.get("limit", 50):
            break
    return lines
