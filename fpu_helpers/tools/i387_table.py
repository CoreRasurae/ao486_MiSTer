#!/usr/bin/env python3
"""i387_table.py - the opcode table of the Intel 80387 PRM (1987), Appendix A, as a
2048-entry reference, and its comparison with the skill database and with v2.

  tools/i387_table.py [--manual <intel_80387_PRM_1987.txt>] [--json <out.json>]
                      [--skill-db] [--v2 <fpu_entry.v> --listing <fpu_ucode.lst>]

The 80387 is the numeric engine of the 80486DX; its opcode table is the
authority for which encodings are instructions and which are reserved
(FPU_LUT_reduction.md 51.1 rule 1).  Every line of the form

    DE   1101 1110   1101 1001      FCOMPP
    DE   1101 1110   1101 0---      reserved
    DC   1101 1100   MOD 000 R/M    FADD double-real
    DC   1101 1100   1100 0 REG     FADD ST(i),ST

is expanded over its don't-cares.  Memory forms (MOD != 11) apply to every
mod = 00 / 01 / 10 encoding of their reg field.
"""
import argparse
import json
import os
import re
import sys

TOOLS = os.path.dirname(os.path.abspath(__file__))


def parse_table(path):
    """fop -> (mnemonic or None when reserved, table text)."""
    lines = open(path, errors="replace").read().split("\n")
    man, n = {}, 0
    for li, l in enumerate(lines):
        # the byte NAME is the key: the text dump has typos in the binary
        # fields ("DA   1010 1010" for FUCOMPP, "DC   1101 100" for DC D8+i)
        m = re.match(r"^(D[89A-F])\s+[01\-]{3,4}\s+[01\-]{3,4}\s+(.+?)\s*$", l)
        if not m:
            continue
        esc = int(m.group(1)[1], 16) - 8            # D8..DF
        parts = re.split(r"\s{2,}", m.group(2))
        modrm, text = parts[0].replace(" ", ""), " ".join(parts[1:]).strip()
        if not text:                                # disposition on the following lines (DB E0 / E1 / E4)
            for l2 in lines[li + 1: li + 8]:
                t = re.search(r"treats it as (\w+)", l2)
                if t:
                    text = t.group(1)
                    break
            if not text:
                continue
        toks = text.split()
        while toks and toks[0] in ("SIB,", "displ"):             # "SIB, displ" addressing notes
            toks = toks[1:]
        mnemonic = None if toks[0].lower().startswith("reserved") else toks[0]
        if modrm.startswith("MOD"):                 # memory form: every mod = 00 / 01 / 10 encoding
            reg = int(modrm[3:6], 2)
            for mod in (0, 1, 2):
                for rm in range(8):
                    man[(esc << 8) | (mod << 6) | (reg << 3) | rm] = (mnemonic, text)
            n += 1
            continue
        bits = modrm.replace("REG", "---")          # "1100 0 REG" = mod, reg, rm = any ST(i)
        if len(bits) != 8 or bits[:2] != "11":
            raise SystemExit("i387_table: cannot read the modrm field %r (line %d)" % (modrm, li + 1))
        free = [i for i, b in enumerate(bits) if b == "-"]
        for k in range(1 << len(free)):
            v = list(bits)
            for j, i in enumerate(free):
                v[i] = str((k >> j) & 1)
            man[(esc << 8) | int("".join(v), 2)] = (mnemonic, text)
        n += 1
    return man, n


def skill_db(harness_dir):
    if os.path.isdir(os.path.join(harness_dir, "scripts")):
        sys.path.insert(0, os.path.join(harness_dir, "scripts"))
    else:
        sys.path.insert(0, harness_dir)
    import x87_opcodes as X
    db = {}
    for mn, op in X.OPS.items():
        kind, val = op["fop"]
        for f in ([val] if kind in ("mem", "fix") else [val + i for i in range(8)]):
            db[f] = mn
    return db, X


def v2_status(entry_v, listing):
    """fop -> entry label of v2 ('illegal' when reserved), from fpu_entry.v + the listing."""
    lab, ent, note = {}, {}, {}
    for m in re.finditer(r"7'h([0-9a-f]{2}): begin e = (?:11|12)'d(\d+); idx = 1'b([01]); end\s*// (\w+)", open(entry_v).read()):
        ent[int(m.group(1), 16)] = (int(m.group(2)), m.group(3) == "1", m.group(4))
    for l in open(listing):
        m = re.match(r"^(?:<([\w,]+)> )?\s*(\d+): [0-9a-f]{36}\s*(?:FL )?(.*)$", l.rstrip("\n"))
        if not m:
            continue
        if m.group(1):
            for n in m.group(1).split(","):
                lab[n] = int(m.group(2))
        note[int(m.group(2))] = m.group(3).strip()
    st = {}
    for fop in range(2048):
        esc, reg, mod, rm = (fop >> 8) & 7, (fop >> 3) & 7, (fop >> 6) & 3, fop & 7
        key = (esc << 4) | (reg << 1) | (1 if mod == 3 else 0)
        if key not in ent:
            st[fop] = "illegal"
            continue
        addr, indexed, label = ent[key]
        g = re.match(r"goto (\w+)", note.get(addr + (rm if indexed else 0), ""))
        st[fop] = "illegal" if (g and g.group(1) == "illegal") else (g.group(1) if g else label)
    return st


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manual", default="/work/fpuwork/intel_80387_PRM_1987.txt")
    ap.add_argument("--skill", default=os.path.normpath(os.path.join(TOOLS, "..", "harness")))
    ap.add_argument("--json")
    ap.add_argument("--skill-db", action="store_true")
    ap.add_argument("--v2")
    ap.add_argument("--listing", default="/work/fpuwork/v2/fpu_ucode.lst")
    a = ap.parse_args()
    man, n = parse_table(a.manual)
    if len(man) != 2048:
        sys.exit("i387_table: table not understood (%d entries)" % len(man))
    n_instr = sum(1 for v in man.values() if v[0])
    print("Intel 80387 PRM Appendix A: %d FOPs, %d instruction encodings, %d reserved (%d table lines)" % (
        len(man), n_instr, len(man) - n_instr, n))
    if a.json:
        json.dump({"%03X" % k: v for k, v in man.items()}, open(a.json, "w"), indent=0, sort_keys=True)
    if a.skill_db:
        import collections
        db, X = skill_db(a.skill)
        print("\nskill database vs the manual (all 2048 FOPs):")
        a_res_db = [f for f in range(2048) if man[f][0] is None and f in db]
        a_man_nodb = [f for f in range(2048) if man[f][0] is not None and f not in db]
        pairs = collections.OrderedDict()
        for f in range(2048):
            if man[f][0] is not None and f in db:
                pairs.setdefault((man[f][0], db[f]), []).append(f)
        print("  reserved in the manual but DEFINED in the database: %d encodings" % len(a_res_db))
        by = collections.OrderedDict()
        for f in a_res_db:
            by.setdefault(db[f], []).append(f)
        for d, fs in by.items():
            print("    database %-10s %s" % (d, " ".join("%03X" % f for f in fs)))
        print("  instructions in the manual with NO database entry: %d encodings" % len(a_man_nodb))
        by = collections.OrderedDict()
        for f in a_man_nodb:
            by.setdefault(man[f][0], []).append(f)
        for d, fs in by.items():
            print("    manual %-10s %s" % (d, " ".join("%03X" % f for f in fs)))
        print("  name pairs (manual <-> database), %d distinct:" % len(pairs))
        for (m, d), fs in pairs.items():
            print("    %-10s <-> %-10s %3d encodings" % (m, d, len(fs)))
    if a.v2:
        st = v2_status(a.v2, a.listing)
        print("\nv2 entry table vs the manual:")
        mis, unimpl, wrong = [], [], []
        for fop in range(2048):
            m, v = man[fop][0], st[fop]
            if m is None and v != "illegal":
                mis.append((fop, v))
            elif m is not None and v == "illegal":
                unimpl.append((fop, m))
        print("  reserved encodings that v2 executes as an instruction (mis-decodes): %d" % len(mis))
        by = {}
        for fop, v in mis:
            by.setdefault(v, []).append(fop)
        for v, fs in sorted(by.items()):
            print("    -> %-12s %s" % (v, " ".join("%03X" % f for f in fs)))
        by = {}
        for fop, m in unimpl:
            by.setdefault(m, []).append(fop)
        print("  instructions of the manual that v2 does not implement yet: %d encodings, %d mnemonics" % (
            len(unimpl), len(by)))
        return 1 if mis else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
