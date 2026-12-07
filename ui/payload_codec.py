"""Lossless compact wire codec (_v: 2) for STATUS and SERIES HTML payloads.

data.json on disk stays in its canonical verbose format so frozen runs and
all Python pipelines remain unchanged. ui/render.py packs STATUS and SERIES
right before embedding into HTML, and extract_legacy() unpacks them back to
the canonical format so ui/rerender.py and legacy upgrades round-trip cleanly.
"""

from __future__ import annotations

_STATUS_FACET_KEYS = frozenset(("town", "brand", "parent", "pdesc", "category", "material", "m", "m_kl", "coverage"))
_SERIES_FACET_KEYS = frozenset(("brand", "parent", "mitigation", "pdesc", "town", "material", "m"))
_SERIES_CELL_KEYS = frozenset(("lm", "o", "n", "r", "rem", "kl"))
_SERIES_KL_KEYS = frozenset(("lm", "o", "n", "r"))
_DOH_PAIR_KEYS = frozenset(("t", "b", "p", "rate", "stock"))


def _num(v):
    """Normalize exact 0.0 float to int 0 so JSON emits '0' instead of '0.0'."""
    if v is None:
        return None
    if v == 0 and isinstance(v, float):
        return 0
    return v


def _clean_nested(obj):
    if isinstance(obj, float):
        return 0 if obj == 0 else obj
    if isinstance(obj, list):
        return [_clean_nested(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _clean_nested(v) for k, v in obj.items()}
    return obj


def _brand_risk_from_tree(tree: dict, n_months: int) -> dict[str, list]:
    """Precompute per-brand monthly [exposure, lnd] totals for Overview."""
    out: dict[str, list[list[float] | None]] = {}
    for town in tree.get("kids") or ():
        for brand in town.get("kids") or ():
            name = brand["name"]
            if name not in out:
                out[name] = [None] * n_months
            arr = out[name]
            bm: list[list[list[float]] | None] = brand.get('m') or []
            for i, cells in enumerate(bm):
                if cells is None:
                    continue
                exp = 0.0
                lnd = 0.0
                for c in cells:
                    exp += c[1]
                    lnd += c[2]
                slot = arr[i]
                if slot is None:
                    arr[i] = [exp, lnd]
                else:
                    slot[0] += exp
                    slot[1] += lnd
    return {k: [[_num(x[0]), _num(x[1])] if x is not None else None for x in v] for k, v in out.items()}


def _pack_status_series(ser: list, n_groups: int, out: list) -> None:
    present = [i for i, gm in enumerate(ser) if gm is not None]
    out.append(len(present))
    for i in present:
        gm = ser[i]
        out.append(i)
        g_code = 0
        vals = []
        for g in range(n_groups):
            c = gm[g]
            s, e, loss = c[0], c[1], c[2]
            if s == 0 and e == 0 and loss == 0:
                code = 0
            elif e == 0 and loss == 0:
                code = 1
                vals.append(_num(s))
            elif e == s and loss == 0:
                code = 2
                vals.append(_num(s))
            else:
                code = 3
                vals.append(_num(s))
                vals.append(_num(e))
                vals.append(_num(loss))
            g_code |= code << (g * 2)
        out.append(g_code)
        if vals:
            out.extend(vals)


def pack_status(status: dict) -> dict:
    """Pack canonical STATUS into lossless _v: 2 wire format when eligible."""
    if (
        not isinstance(status, dict)
        or status.get("_v") == 2
        or not isinstance(status.get("facets"), list)
        or not isinstance(status.get("groups"), list)
        or not isinstance(status.get("labels"), list)
        or not isinstance(status.get("total"), dict)
        or not isinstance(status.get("total_kl"), dict)
    ):
        return status
    groups = status["groups"]
    n_groups = len(groups)
    n_months = len(status["labels"])
    if n_groups > 15:
        return status
    facets = status["facets"]
    for f in facets:
        if not isinstance(f, dict) or not _STATUS_FACET_KEYS.issuperset(f.keys()):
            return status
        if "m" not in f or "m_kl" not in f:
            return status

    dicts = {k: [] for k in ("T", "B", "P", "D", "C", "M")}
    maps = {k: {} for k in ("T", "B", "P", "D", "C", "M")}

    def intern(bucket: str, val) -> int:
        if val is None:
            return -1
        s = val if isinstance(val, str) else str(val)
        m = maps[bucket]
        idx = m.get(s)
        if idx is None:
            idx = len(dicts[bucket])
            m[s] = idx
            dicts[bucket].append(s)
        return idx

    f_rows: list[int] = []
    bdt: list = []
    kl: list = []
    f_append = f_rows.append
    for f in facets:
        f_append(intern("T", f.get("town")))
        f_append(intern("B", f.get("brand")))
        f_append(intern("P", f.get("parent")))
        f_append(intern("D", f.get("pdesc")))
        f_append(intern("C", f.get("category")))
        f_append(intern("M", f.get("material")))
        _pack_status_series(f["m"], n_groups, bdt)
        _pack_status_series(f["m_kl"], n_groups, kl)

    total = status["total"]
    total_kl = status["total_kl"]
    packed = {
        k: v
        for k, v in status.items()
        if k not in ("facets", "total", "total_kl")
    }
    packed["_v"] = 2
    packed["total"] = {
        "name": total.get("name", "All towns"),
        "id": total.get("id", "total"),
        "m": _clean_nested(total.get("m", [])),
        "brand_risk": _brand_risk_from_tree(total, n_months),
    }
    packed["total_kl"] = {
        "name": total_kl.get("name", "All towns"),
        "id": total_kl.get("id", "total"),
        "m": _clean_nested(total_kl.get("m", [])),
        "brand_risk": _brand_risk_from_tree(total_kl, n_months),
    }
    packed["dict"] = dicts
    packed["f"] = f_rows
    if any('coverage' in row for row in facets):
        packed['facet_coverage'] = [_clean_nested(row.get('coverage')) for row in facets]
    packed["bdt"] = bdt
    packed["kl"] = kl
    return packed


def _unpack_status_series(buf: list, pos: int, n_months: int, n_groups: int) -> tuple[list, int]:
    count = buf[pos]
    pos += 1
    ser: list = [None] * n_months
    for _ in range(count):
        mi = buf[pos]
        g_code = buf[pos + 1]
        pos += 2
        month = []
        for g in range(n_groups):
            code = (g_code >> (g * 2)) & 3
            if code == 0:
                month.append([0.0, 0.0, 0.0])
            elif code == 1:
                month.append([buf[pos], 0.0, 0.0])
                pos += 1
            elif code == 2:
                v = buf[pos]
                month.append([v, v, 0.0])
                pos += 1
            else:
                month.append([buf[pos], buf[pos + 1], buf[pos + 2]])
                pos += 3
        ser[mi] = month
    return ser, pos


def _rebuild_status_tree(facets: list[dict], field: str, root_m: list, n_months: int, n_groups: int, root_name: str) -> dict:
    def make_node(name, key, **extra):
        return {"name": name, "id": key, "m": [None] * n_months, "kids": [], **extra}

    def add_series(node: dict, ser: list) -> None:
        nm = node["m"]
        for i, cells in enumerate(ser):
            if cells is None:
                continue
            dst = nm[i]
            if dst is None:
                dst = [[0.0, 0.0, 0.0] for _ in range(n_groups)]
                nm[i] = dst
            for g in range(n_groups):
                c = cells[g]
                d = dst[g]
                d[0] += c[0]
                d[1] += c[1]
                d[2] += c[2]

    root = {"name": root_name, "id": "total", "m": root_m, "kids": []}
    towns: dict[str, dict] = {}
    brands: dict[tuple[str, str], dict] = {}
    parents: dict[tuple[str, str, str], dict] = {}
    for f in facets:
        t, b, p = f["town"], f["brand"], f["parent"]
        tn = towns.get(t)
        if tn is None:
            tn = make_node(t, f"t{len(towns)}", level=0)
            towns[t] = tn
            root["kids"].append(tn)
        bn = brands.get((t, b))
        if bn is None:
            bn = make_node(b, f"b{len(brands)}", level=1, town=t)
            brands[(t, b)] = bn
            tn["kids"].append(bn)
        pn = parents.get((t, b, p))
        if pn is None:
            pn = make_node(f["pdesc"], f"p{len(parents)}", level=2, town=t, brand=b, code=p)
            parents[(t, b, p)] = pn
            bn["kids"].append(pn)
        ser = f[field]
        add_series(tn, ser)
        add_series(bn, ser)
        add_series(pn, ser)
    return root


def unpack_status(status: dict) -> dict:
    """Restore _v: 2 STATUS back to canonical dict format."""
    if not isinstance(status, dict) or status.get("_v") != 2:
        return status
    labels = status["labels"]
    groups = status["groups"]
    n_months, n_groups = len(labels), len(groups)
    d = status["dict"]
    t_arr, b_arr, p_arr, d_arr, c_arr, m_arr = d["T"], d["B"], d["P"], d["D"], d["C"], d["M"]
    f_rows = status["f"]
    bdt = status["bdt"]
    kl = status["kl"]
    n_facets = len(f_rows) // 6
    b_pos = 0
    k_pos = 0
    facets = []
    for idx in range(n_facets):
        base = idx * 6
        ti, bi, pi, di, ci, mi = (
            f_rows[base],
            f_rows[base + 1],
            f_rows[base + 2],
            f_rows[base + 3],
            f_rows[base + 4],
            f_rows[base + 5],
        )
        m_bdt, b_pos = _unpack_status_series(bdt, b_pos, n_months, n_groups)
        m_kl, k_pos = _unpack_status_series(kl, k_pos, n_months, n_groups)
        row = {
            "town": None if ti < 0 else t_arr[ti],
            "brand": None if bi < 0 else b_arr[bi],
            "parent": None if pi < 0 else p_arr[pi],
            "pdesc": None if di < 0 else d_arr[di],
            "category": None if ci < 0 else c_arr[ci],
            "m": m_bdt,
            "m_kl": m_kl,
        }
        if mi >= 0:
            row["material"] = m_arr[mi]
        facet_coverage = status.get('facet_coverage')
        if facet_coverage is not None and facet_coverage[idx] is not None:
            row['coverage'] = facet_coverage[idx]
        facets.append(row)

    out = {
        k: v
        for k, v in status.items()
        if k not in ("_v", "dict", "f", "bdt", "kl", "total", "total_kl", "facet_coverage")
    }
    out["total"] = _rebuild_status_tree(
        facets, "m", status["total"]["m"], n_months, n_groups, status["total"].get("name", "All towns")
    )
    out["total_kl"] = _rebuild_status_tree(
        facets, "m_kl", status["total_kl"]["m"], n_months, n_groups, status["total_kl"].get("name", "All towns")
    )
    out["facets"] = facets
    return out


def _pack_doh(doh: dict) -> dict:
    if not isinstance(doh, dict) or doh.get("_pv") == 2 or not isinstance(doh.get("pairs"), list):
        return doh
    pairs = doh["pairs"]
    for p in pairs:
        if not isinstance(p, dict) or not _DOH_PAIR_KEYS.issuperset(p.keys()):
            return doh
    dicts = {k: [] for k in ("T", "B", "P", "G")}
    maps = {k: {} for k in ("T", "B", "P", "G")}

    def intern(bucket: str, val) -> int:
        if val is None:
            return -1
        s = val if isinstance(val, str) else str(val)
        m = maps[bucket]
        idx = m.get(s)
        if idx is None:
            idx = len(dicts[bucket])
            m[s] = idx
            dicts[bucket].append(s)
        return idx

    prows: list = []
    pstock: list = []
    for p in pairs:
        prows.append(intern("T", p.get("t")))
        prows.append(intern("B", p.get("b")))
        prows.append(intern("P", p.get("p")))
        prows.append(_num(p.get("rate")))
        st = p.get("stock") or {}
        pstock.append(len(st))
        for gk, gv in st.items():
            pstock.append(intern("G", gk))
            pstock.append(_num(gv))
    out = {k: v for k, v in doh.items() if k != "pairs"}
    out["_pv"] = 2
    out["pdict"] = dicts
    out["prows"] = prows
    out["pstock"] = pstock
    return out


def _unpack_doh(doh: dict) -> dict:
    if not isinstance(doh, dict) or doh.get("_pv") != 2:
        return doh
    d = doh["pdict"]
    t_arr, b_arr, p_arr, g_arr = d["T"], d["B"], d["P"], d["G"]
    prows = doh["prows"]
    pstock = doh["pstock"]
    n = len(prows) // 4
    s_pos = 0
    pairs = []
    for i in range(n):
        base = i * 4
        ti, bi, pi, rate = prows[base], prows[base + 1], prows[base + 2], prows[base + 3]
        cnt = pstock[s_pos]
        s_pos += 1
        stock = {}
        for _ in range(cnt):
            stock[g_arr[pstock[s_pos]]] = pstock[s_pos + 1]
            s_pos += 2
        pairs.append({
            "t": None if ti < 0 else t_arr[ti],
            "b": None if bi < 0 else b_arr[bi],
            "p": None if pi < 0 else p_arr[pi],
            "rate": rate,
            "stock": stock,
        })
    out = {k: v for k, v in doh.items() if k not in ("_pv", "pdict", "prows", "pstock")}
    out["pairs"] = pairs
    return out


def _r_code(lm, o, r) -> int:
    """0=null, 1=exact lm, 2=exact (lm - o), 3=explicit."""
    if r is None:
        return 0
    if lm is not None and r == lm:
        return 1
    if lm is not None and o is not None and (lm - o) == r:
        return 2
    return 3


def pack_series(series: dict) -> dict:
    """Pack canonical SERIES facets and DOH pairs into lossless _v: 2 wire format."""
    if not isinstance(series, dict) or series.get("_v") == 2:
        return series
    out = dict(series)
    if "doh" in out and isinstance(out["doh"], dict):
        out["doh"] = _pack_doh(out["doh"])
    if isinstance(out.get("measures"), dict) and isinstance(out.get("labels"), list) and isinstance(out.get("groups"), list):
        measures = {}
        for name, measure in out["measures"].items():
            if isinstance(measure, dict):
                packed = pack_series({**measure, "labels": out["labels"], "groups": out["groups"]})
                measures[name] = {k: v for k, v in packed.items() if k not in ("labels", "groups")}
            else:
                measures[name] = measure
        out["measures"] = measures
    facets = out.get("facets")
    groups = out.get("groups")
    if not isinstance(facets, list) or not isinstance(groups, list) or len(groups) > 30:
        return out
    n_groups = len(groups)
    for f in facets:
        if not isinstance(f, dict) or not _SERIES_FACET_KEYS.issuperset(f.keys()) or "m" not in f:
            return out
        for gm in f["m"]:
            if gm is None:
                continue
            for c in gm:
                if c is None:
                    continue
                if not isinstance(c, dict) or not _SERIES_CELL_KEYS.issuperset(c.keys()):
                    return out
                ckl = c.get("kl")
                if ckl is not None and (not isinstance(ckl, dict) or not _SERIES_KL_KEYS.issuperset(ckl.keys())):
                    return out

    dicts = {k: [] for k in ("B", "P", "D", "T", "G", "M", "R")}
    maps = {k: {} for k in ("B", "P", "D", "T", "G", "M", "R")}

    def intern(bucket: str, val) -> int:
        if val is None:
            return -1
        s = val if isinstance(val, str) else str(val)
        m = maps[bucket]
        idx = m.get(s)
        if idx is None:
            idx = len(dicts[bucket])
            m[s] = idx
            dicts[bucket].append(s)
        return idx

    frows: list[int] = []
    fcells: list = []
    fr_add = frows.append
    fc_add = fcells.append
    for f in facets:
        fr_add(intern("B", f.get("brand")))
        fr_add(intern("P", f.get("parent")))
        fr_add(intern("D", f.get("pdesc")))
        fr_add(intern("T", f.get("town")))
        fr_add(intern("G", f.get("mitigation")))
        fr_add(intern("M", f.get("material")))
        fm = f["m"]
        present = [i for i, gm in enumerate(fm) if gm is not None]
        fc_add(len(present))
        for i in present:
            gm = fm[i]
            fc_add(i)
            g_mask = 0
            for g in range(n_groups):
                if gm[g] is not None:
                    g_mask |= 1 << g
            fc_add(g_mask)
            for g in range(n_groups):
                c = gm[g]
                if c is None:
                    continue
                lm, o, n, r = c.get("lm"), c.get("o"), c.get("n"), c.get("r")
                rc = _r_code(lm, o, r)
                fl = (1 if lm is not None else 0) | (2 if o is not None else 0) | (4 if n is not None else 0) | (rc << 3)
                ckl = c.get("kl")
                klm = ko = kn = kr = None
                kl_rc = 0
                if ckl is not None:
                    klm, ko, kn, kr = ckl.get("lm"), ckl.get("o"), ckl.get("n"), ckl.get("r")
                    kl_rc = _r_code(klm, ko, kr)
                    fl |= 32 | (64 if klm is not None else 0) | (128 if ko is not None else 0) | (256 if kn is not None else 0) | (kl_rc << 9)
                rem = c.get("rem")
                if rem is not None:
                    fl |= 2048
                fc_add(fl)
                if lm is not None:
                    fc_add(_num(lm))
                if o is not None:
                    fc_add(_num(o))
                if n is not None:
                    fc_add(_num(n))
                if rc == 3:
                    fc_add(_num(r))
                if ckl is not None:
                    if klm is not None:
                        fc_add(_num(klm))
                    if ko is not None:
                        fc_add(_num(ko))
                    if kn is not None:
                        fc_add(_num(kn))
                    if kl_rc == 3:
                        fc_add(_num(kr))
                if rem is not None:
                    fc_add(intern("R", rem))

    out.pop("facets", None)
    out["_v"] = 2
    out["fdict"] = dicts
    out["frows"] = frows
    out["fcells"] = fcells
    return out


def unpack_series(series: dict) -> dict:
    """Restore _v: 2 SERIES facets and DOH pairs back to canonical format."""
    if not isinstance(series, dict):
        return series
    out = dict(series)
    if "doh" in out and isinstance(out["doh"], dict) and out["doh"].get("_pv") == 2:
        out["doh"] = _unpack_doh(out["doh"])
    if isinstance(out.get("measures"), dict) and isinstance(out.get("labels"), list) and isinstance(out.get("groups"), list):
        measures = {}
        for name, measure in out["measures"].items():
            if isinstance(measure, dict) and measure.get("_v") == 2:
                unpacked = unpack_series({**measure, "labels": out["labels"], "groups": out["groups"]})
                measures[name] = {k: v for k, v in unpacked.items() if k not in ("labels", "groups")}
            else:
                measures[name] = measure
        out["measures"] = measures
    if out.get("_v") != 2:
        return out
    n_months = len(out["labels"])
    n_groups = len(out["groups"])
    d = out["fdict"]
    b_arr, p_arr, d_arr, t_arr, g_arr, m_arr, r_arr = d["B"], d["P"], d["D"], d["T"], d["G"], d["M"], d["R"]
    frows = out["frows"]
    fcells = out["fcells"]
    n_facets = len(frows) // 6
    pos = 0
    facets = []
    for idx in range(n_facets):
        base = idx * 6
        bi, pi, di, ti, gi, mi = (
            frows[base],
            frows[base + 1],
            frows[base + 2],
            frows[base + 3],
            frows[base + 4],
            frows[base + 5],
        )
        m_cnt = fcells[pos]
        pos += 1
        m_ser: list = [None] * n_months
        for _ in range(m_cnt):
            m_idx = fcells[pos]
            g_mask = fcells[pos + 1]
            pos += 2
            month: list = [None] * n_groups
            for g in range(n_groups):
                if not (g_mask & (1 << g)):
                    continue
                fl = fcells[pos]
                pos += 1
                lm = fcells[pos] if (fl & 1) else None
                if fl & 1:
                    pos += 1
                o = fcells[pos] if (fl & 2) else None
                if fl & 2:
                    pos += 1
                n = fcells[pos] if (fl & 4) else None
                if fl & 4:
                    pos += 1
                rc = (fl >> 3) & 3
                if rc == 0:
                    r = None
                elif rc == 1:
                    r = lm
                elif rc == 2:
                    if lm is None or o is None:
                        raise ValueError('Packed movement reduction lacks opening or carried amount')
                    r = lm - o
                else:
                    r = fcells[pos]
                    pos += 1
                ckl = None
                if fl & 32:
                    klm = fcells[pos] if (fl & 64) else None
                    if fl & 64:
                        pos += 1
                    ko = fcells[pos] if (fl & 128) else None
                    if fl & 128:
                        pos += 1
                    kn = fcells[pos] if (fl & 256) else None
                    if fl & 256:
                        pos += 1
                    kl_rc = (fl >> 9) & 3
                    if kl_rc == 0:
                        kr = None
                    elif kl_rc == 1:
                        kr = klm
                    elif kl_rc == 2:
                        if klm is None or ko is None:
                            raise ValueError('Packed volume reduction lacks opening or carried amount')
                        kr = klm - ko
                    else:
                        kr = fcells[pos]
                        pos += 1
                    ckl = {"lm": klm, "o": ko, "n": kn, "r": kr}
                rem = None
                if fl & 2048:
                    rem = r_arr[fcells[pos]]
                    pos += 1
                cell = {"lm": lm, "o": o, "n": n, "r": r, "rem": rem}
                if ckl is not None:
                    cell["kl"] = ckl
                month[g] = cell
            m_ser[m_idx] = month
        row = {
            "brand": None if bi < 0 else b_arr[bi],
            "parent": None if pi < 0 else p_arr[pi],
            "pdesc": None if di < 0 else d_arr[di],
            "town": None if ti < 0 else t_arr[ti],
            "m": m_ser,
        }
        if gi >= 0:
            row["mitigation"] = g_arr[gi]
        if mi >= 0:
            row["material"] = m_arr[mi]
        facets.append(row)

    for k in ("_v", "fdict", "frows", "fcells"):
        out.pop(k, None)
    out["facets"] = facets
    return out


def pack_payload(payload: dict) -> dict:
    """Return a shallow copy of payload with STATUS and SERIES packed for HTML embedding."""
    if not isinstance(payload, dict):
        return payload
    out = dict(payload)
    if "STATUS" in out and isinstance(out["STATUS"], dict):
        out["STATUS"] = pack_status(out["STATUS"])
    if "SERIES" in out and isinstance(out["SERIES"], dict):
        out["SERIES"] = pack_series(out["SERIES"])
    return out


def unpack_payload(payload: dict) -> dict:
    """Return a shallow copy of payload with _v: 2 STATUS and SERIES expanded to canonical form."""
    if not isinstance(payload, dict):
        return payload
    out = dict(payload)
    if "STATUS" in out and isinstance(out["STATUS"], dict):
        out["STATUS"] = unpack_status(out["STATUS"])
    if "SERIES" in out and isinstance(out["SERIES"], dict):
        out["SERIES"] = unpack_series(out["SERIES"])
    return out
