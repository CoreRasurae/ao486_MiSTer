#!/usr/bin/env python3
"""fpu_isa.py - microinstruction assembler library for the v2 FPU core.

Field positions and encodings are parsed from rtl/ao486/fpu/fpu_def.v, so the
RTL and the assembler can never disagree.  Microprograms are written with
the `Ucode` class (see fpu_ucode.py):

    u = Ucode()                              # one control store
    u.lbl("fadd")                            # label at the next word
    u(alu=ALU_ADD, a=W_A0, b=W_B0, d=W_T0)   # T0 = A0 + B0, flags update
    u(branch="spec", cond=BC_CLS, cls=(0, CLS_QNAN, CLT_EQ))
    u(call2="roundpack")                     # LINK2 <- next, jump
    u(ret2=True)                             # return to LINK2
    u(fx=FX_PUSH, wd=WD_ASSEMBLED, a=W_F0, b=W_T4, res=True, done=True)

Every word is the next-address control of its own stream; NEXT (the
following word) is implicit unless branch/call/ret say otherwise.

Word keywords (all optional):
  branch=<label> cond=<BC_*>   conditional / unconditional jump (goto= is an alias)
  jdisp=True                   the taken branch goes to BADDR + dispatch index DIDX
  call=<label> [cond]          jump to BADDR, LINK <- NEXT (when taken)
  call2= call3= call4=         the same with the nested link registers LINK2..LINK4
  ret=True [cond]              jump to LINK   (ret2= ret3= ret4= : LINK2..LINK4)
  next=<label>                 explicit fall-through / return address (with call)
  done=True                    last word of the command
  a= b= d=                     WRF read ports / destination (0..15 WRF, 16..31 I/O)
  we=True wsrc=True(=shifter)  write enable / write the shifter output instead of the ALU
                               (wsrc only with a WRF destination)
  alu=ALU_* [cin=CIN_*]        ALU operation (flags update unless fl=False); the operands are
                               registers only: WRF, CA / CB, y_r, PROD, immediate, register-
                               backed data-in sources - stack-port operands are captured
                               (cap=), loaded (din= with d=) or shifted (shb), never an ALU
                               operand (the branch loop must not start in the stack file)
  bsel=BSEL_*  din=DIN_*       ALU B input (din= selects the data-in mux, B side - register-
                               backed sources only; with shb= the shifter takes any source)
  din_a=DIN_*                  shifter high word / LZC from the data-in mux, A side; with d=
                               and no alu=: a load (d <- data-in A).  With alu= the ALU A
                               operand is a register only (a=, ca=True, cb=True)
  ca=True / cb=True            A operand = capture register CA / CB
  cap=0..3                     capture registers at the end of the word: 1 CA <- data-in A,
                               2 CB <- data-in B, 3 both (a swap-mode word swaps them)  With
                                ca= / cb= / a= the word reads the register operand and captures a
                                new value in the same word (non-blocking); no alu= in such a word
  shb=True                     shifter low word = ALU B input (instead of WRF[B])
  imm= [ims=True]              16-bit immediate (negative values are encoded 2c)
  shamt=SH_*                   shift amount source: SH_IMM = imm= signed amount [-68, 59] (stored as the
                               window start amount + 68 in IMM[6:0]; the only use of imm= in that word),
                               SH_SHREG (12-bit register, ims= : left shift), SH_NEG_LZC, SH_SF
  shen=True shfs=True shstk=True   shifter: update Y/JAM, sticky fold, STK |= JAM
  mul=True                     multiplier operand registers <- A / B (B = ALU B input with
                               shb=); PROD holds the product from the second word after
  sf=(dst, SFOP_*)             SF[dst] <- source; sf=(d, SFOP_COND) with fcond=<BC_*> (and no
                                exception flag) captures that condition into SF[d]
  stka= stkb=                  stack port indices (6 = memory operand, 7 = fop[2:0])
  fx=FX_*                      side effect (small operands in imm)
  fie= fpe= fue= foe= fze= fde= fflags=True
                               raise IE / PE / UE / OE / ZE / DE (or PE,UE from the round
                               flags); unconditional (cond= stays with the branch) unless
                               fcond=<BC_*> names a condition for the flags (no branch then)
  wd=WD_*                      stack write data source
    amode=True                 WD_ASSEMBLED: precision mask / zero / tiny / underflow fields
    raw=True                   WD_CVT32 / CVT64: NaN quiet bit as encoded (IMM[6]; the
                               arithmetic / compare memory forms - a signalling NaN raises IE)
  cls=(port, CLS_*, CLT_*)     operand-class test of the branch condition
  wait=WAIT_*                  hold the word until the resource is ready
  res=True                     result port <- WDATA
  fl=True/False                same-word flags
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, "..", ".."))
DEF_FILE = os.path.join(REPO, "rtl", "ao486", "fpu", "fpu_def.v")

FIELDS = {}
CONSTS = {}


def _load():
    text = open(DEF_FILE).read()
    for m in re.finditer(r"`define\s+(FUC_\w+)\s+(\d+):(\d+)", text):
        FIELDS[m.group(1)[4:]] = (int(m.group(2)), int(m.group(3)))
    for m in re.finditer(r"`define\s+(FUC_\w+)\s+(\d+)\s*(?://.*)?$", text, re.M):
        n = int(m.group(2))
        FIELDS.setdefault(m.group(1)[4:], (n, n))
    for m in re.finditer(r"`define\s+(\w+)\s+(\d+)'d(\d+)", text):
        CONSTS[m.group(1)] = int(m.group(3))
    for m in re.finditer(r"`define\s+(\w+)\s+(\d+)'b([01]+)", text):
        CONSTS[m.group(1)] = int(m.group(3), 2)


_load()
g = globals()
g.update(CONSTS)          # ALU_ADD, BC_Z, FX_DONE, ... usable as plain names
g["FIELDS"] = FIELDS

# data-in sources that come from the stack ports (LUTRAM behind an address
# decoder): too late for the same-word flags of an ALU operand
SLOW_DIN = {CONSTS[k] for k in ("DIN_STA_SIG", "DIN_STA_ES", "DIN_STB_SIG", "DIN_STB_ES",
                                "DIN_STA_ESD", "DIN_STB_ESD")}

WIDTH = 144
DEPTH = 4096

FLAG_KEYS = ("fie", "fpe", "fue", "foe", "fze", "fde", "fflags")


def name_of(prefix, value):
    for k, v in sorted(CONSTS.items()):
        if k.startswith(prefix + "_") and v == value:
            return k[len(prefix) + 1:]
    return str(value)


class AsmError(Exception):
    pass


class Ucode:
    def __init__(self, depth=DEPTH):
        self.words = []
        self.labels = {}
        self.refs = []           # (word_index, field, label)
        self.depth = depth
        self.listing = []        # (index, note)
        self.entries = {}        # key -> (label, indexed)
        self.explicit_next = set()
        self.stkb_default = None # stack port b index implied for port-b words

    # ---------------------------------------------------------------- layout
    def __pos(self):
        return len(self.words)

    def lbl(self, name):
        if name in self.labels:
            raise AsmError("duplicate label %s" % name)
        self.labels[name] = len(self.words)
        return self

    def align(self, n):
        while len(self.words) % n:
            self.emit({}, "padding")
        return self

    def entry(self, key, label, indexed=False):
        """entry(key) = label (or label[9:3] ++ fop[2:0] when indexed)."""
        if key in self.entries:
            raise AsmError("entry key %#x already defined (%s)" % (key, self.entries[key][0]))
        self.entries[key] = (label, indexed)
        return self

    # ---------------------------------------------------------------- words
    def __call__(self, comment="", **f):
        return self.emit(f, comment)

    def goto(self, label, **kw):
        f = {"branch": label}
        f.update(kw)
        return self.emit(f, "goto %s" % label)

    def ret(self, **kw):
        f = {"ret": True}
        f.update(kw)
        return self.emit(f, "ret")

    def call(self, label, **kw):
        f = {"call": label}
        f.update(kw)
        return self.emit(f, "call %s" % label)

    def alu(self, aluop, d, a=None, b=None, **kw):
        """d = ALU(a, b) with write enable and flag update."""
        f = {"alu": aluop, "d": d, "we": True}
        if a is not None:
            f["a"] = a
        if b is not None:
            f["b"] = b
        f.update(kw)
        return self.emit(f)

    def load(self, d, din, **kw):
        f = {"d": d, "din": din, "we": True}
        f.update(kw)
        return self.emit(f)

    def emit(self, f=None, comment=""):
        f = dict(f or {})
        w = {}
        src = []
        lvl = 0                   # call level of this word (link register used)
        unknown = set(f) - {"comment"} - set(WORD_KEYS)
        if unknown:
            raise AsmError("unknown word keyword(s) %s" % sorted(unknown))
        # control flow
        if "goto" in f:                       # unconditional branch (alias)
            if "branch" in f or "cond" in f:
                raise AsmError("word %d: goto with branch/cond" % len(self.words))
            f["branch"] = f.pop("goto")
        nk = [k for k in ("call", "call2", "call3", "call4") if k in f]
        rk = [k for k in ("ret", "ret2", "ret3", "ret4") if k in f]
        if len(nk) > 1 or len(rk) > 1 or (nk and rk):
            raise AsmError("word %d: conflicting call/ret levels" % len(self.words))
        # a call may name its return address with next= (CALL stores NEXT);
        # everything else is exclusive
        if ("next" in f and ("branch" in f or rk)) or ("branch" in f and (nk or rk)):
            raise AsmError("word %d: branch/call/ret/next are mutually exclusive" % len(self.words))
        cond = f.get("cond", 0)
        if "branch" in f:
            self.refs.append((len(self.words), "BADDR", f["branch"]))
            w["BCOND"] = cond if cond else CONSTS["BC_ALWAYS"]
            w["BREN"] = 1
            if f.get("jdisp"):
                w["JDISP"] = 1
                src.append("if %s disp %s" % (name_of("BC", cond), f["branch"]) if cond else "disp %s" % f["branch"])
            else:
                src.append("if %s goto %s" % (name_of("BC", cond), f["branch"]) if cond else "goto %s" % f["branch"])
        elif nk:
            k = nk[0]
            tgt = f[k]
            lvl = int(k[4]) - 1 if len(k) > 4 else 0     # call, call2, call3, call4
            self.refs.append((len(self.words), "BADDR", tgt))
            w["CALL"] = 1
            w["BCOND"] = cond if cond else CONSTS["BC_ALWAYS"]
            w["BREN"] = 1
            src.append("%s %s%s" % (k, tgt, (" if %s" % name_of("BC", cond)) if cond else ""))
        elif rk:
            k = rk[0]
            lvl = int(k[3]) - 1 if len(k) > 3 else 0     # ret, ret2, ret3, ret4
            w["BLINK"] = 1
            w["BCOND"] = cond if cond else CONSTS["BC_ALWAYS"]
            w["BREN"] = 1
            src.append(k + ((" if %s" % name_of("BC", cond)) if cond else ""))
        if "next" in f:
            self.refs.append((len(self.words), "NEXT", f["next"]))
            self.explicit_next.add(len(self.words))
        if "cls" in f:
            port, cls, test = f["cls"]
            w["CLS"] = (port << 5) | (cls << 2) | test        # {port, class[2:0], test[1:0]}
        if "wait" in f:
            w["WAIT"] = f["wait"]
        if f.get("done"):
            w["DONE"] = 1
        if f.get("res"):
            w["RES"] = 1
        if "fl" in f:
            w["FL"] = 1 if f["fl"] else 0
        elif "alu" in f:
            w["FL"] = 1
        # T14: no same-word zero test.  BC_Z / BC_NZ / BC_ZS always read the
        # registered flags: the zero flag of the ALU result sits behind a
        # second carry chain and the branch loop would not close through it
        if w.get("FL") and w.get("BCOND") in (CONSTS["BC_Z"], CONSTS["BC_NZ"], CONSTS["BC_ZS"]):
            raise AsmError("word %d: live flags with %s: no same-word zero test (the zero flag of the ALU "
                           "result is behind a second carry chain; the branch loop would not close); "
                           "branch in the next word, or test the sign / carry (S NS C NC NEGM FIX CARRY)"
                           % (len(self.words), name_of("BC", w["BCOND"])))
        # a destination with neither ALU nor shifter as source would write the
        # A register: that is never intended
        # A operand source of the ALU / shifter / LZC: WRF register (a=),
        # data-in A (din_a=) or a capture register (ca= / cb=), never more
        # than one.  With cap= a din_a= that is not the A operand names the
        # capture source (CA <- data-in A) while a= names the A operand -
        # or ca= / cb= names it: the capture register is read as the operand
        # (ALU / multiplier A operand) and overwritten at the end of the
        # word (non-blocking in fpu_core; the capture path control store ->
        # stack -> data-in multiplexer -> capture register is the one the
        # entry words already use).  No ALU operation in such a word.
        asrc = [k for k in ("a", "din_a", "ca", "cb") if k in f and (k == "a" or f[k])]
        cap_src = asrc in (["a", "din_a"], ["din_a", "ca"], ["din_a", "cb"])
        if len(asrc) > 1 and not (cap_src and "cap" in f and "alu" not in f):
            raise AsmError("word %d: a= / din_a= / ca= / cb= are mutually exclusive" % len(self.words))
        if f.get("ca"):
            w["ASEL2"] = 1
        if f.get("cb"):
            w["ASEL2"] = 1
            w["ASEL"] = 1
        if "cap" in f:
            if f["cap"] < 0 or f["cap"] > 3:
                raise AsmError("word %d: cap= must be 0..3" % len(self.words))
            if f["cap"] & 1 and "din_a" not in f:
                raise AsmError("word %d: cap= %d needs din_a= (the source of CA)" % (len(self.words), f["cap"]))
            if f["cap"] & 2 and "din" not in f:
                raise AsmError("word %d: cap= %d needs din= (the source of CB)" % (len(self.words), f["cap"]))
            w["CAP"] = f["cap"]
        if "d" in f and not ("alu" in f or "din" in f or "din_a" in f or "bsel" in f or f.get("wsrc")
                             or f.get("ca") or f.get("cb")):
            raise AsmError("word %d: destination without a data source (alu/din/din_a/bsel/wsrc)" % len(self.words))
        # timing rules of the microcode (FPU_LUT_reduction.md 47.10): the
        # branch loop control store -> ALU -> flags -> next address only
        # closes over register operands; the shifter output goes to the WRF
        # only; the assembled / f32 / f64 write data comes from the WRF
        # the ALU operands are registers only: A = WRF[A] / CA / CB, B = the
        # BSEL sources with the register-backed data-in sources (DIN_LZC,
        # DIN_SHREG, DIN_PCLOW, DIN_MEM_*, ...).  A stack-port operand goes
        # through the capture registers (cap=), the shifter (shb with din=) or
        # a write-data pass (din= / din_a= with d= and no alu=)
        if "alu" in f:
            if "din_a" in f and not ("a" in f and "cap" in f):
                raise AsmError("word %d: alu= with din_a=: the ALU A operand is a register (a=, ca=True, "
                               "cb=True); capture the operand with cap= in an earlier word, or load it "
                               "(din_a= with d=, no alu=)" % len(self.words))
            if "din" in f and f["din"] in SLOW_DIN:
                raise AsmError("word %d: alu= with a stack-port data-in operand (din=%s): stack operands "
                               "never reach the ALU (the branch loop control store -> stack -> ALU -> "
                               "flags -> control store does not fit the period); capture it (cap=), load "
                               "it into the WRF, or use a hardwired condition"
                               % (len(self.words), name_of("DIN", f["din"])))
        if f.get("wsrc") and "d" in f and f["d"] >= 16:
            raise AsmError("word %d: the shifter output (wsrc) can only be written to the WRF" % len(self.words))
        if (f.get("wd") in (CONSTS["WD_ASSEMBLED"], CONSTS["WD_F32"], CONSTS["WD_F64"])
                and ("din_a" in f or f.get("ca") or f.get("cb"))):
            raise AsmError("word %d: the assembled / f32 / f64 write data takes the frame from WRF[A] "
                           "(a=), not from a data-in operand" % len(self.words))
        # datapath
        for k, fld in (("a", "AADR"), ("b", "BADR"), ("stka", "STKA"), ("stkb", "STKB"),
                       ("sf", None)):
            if k in f:
                if k == "sf":
                    d, op = f[k]
                    w["SFD"], w["SFOP"] = d, op
                else:
                    w[fld] = f[k]
        if "d" in f:
            w["DADR"] = f["d"]
            if not f.get("we"):
                raise AsmError("word %d: destination without we" % len(self.words))
        elif f.get("we"):
            raise AsmError("word %d: we without destination" % len(self.words))
        if f.get("we"):
            w["WE"] = 1
        if f.get("wsrc"):
            w["WSRC"] = 1                  # writes the shifter output (registered or not)
        if f.get("shb"):
            w["SHB"] = 1
        # a load through the B path (din / immediate) without an explicit ALU
        # operation passes B (no flags unless alu= is given or fl=True)
        if "alu" in f:
            if f["alu"] in (CONSTS["ALU_NOT"], CONSTS["ALU_SE"], CONSTS["ALU_BCDADJ"]):
                raise AsmError("word %d: ALU operation %s is not implemented in the core (R6, 2026-12-18)"
                               % (len(self.words), name_of("ALU", f["alu"])))
            w["ALUOP"] = f["alu"]
        elif "din" in f or f.get("bsel") == CONSTS["BSEL_IMM"]:
            w["ALUOP"] = CONSTS["ALU_B"]         # (a load: the write data is the pass, not this)
        elif f.get("ca") or f.get("cb"):
            w["ALUOP"] = CONSTS["ALU_A"]         # the capture register passes to d
        elif "din_a" in f:
            w["ALUOP"] = CONSTS["ALU_A"]
        if "cin" in f:
            w["CIN"] = f["cin"]
        if "din" in f:
            if "bsel" in f:
                raise AsmError("word %d: din and bsel together" % len(self.words))
            w["BSEL"] = CONSTS["BSEL_DIN"]
            w["DINSEL"] = f["din"]
            # a load: the destination takes data-in B (no ALU operation)
            if "d" in f and "alu" not in f and not f.get("wsrc"):
                w["WDPASS"] = 1
        elif "bsel" in f:
            w["BSEL"] = f["bsel"]
        if "din_a" in f:
            if f["din_a"] >= 4:
                raise AsmError("word %d: din_a code %d outside 0..3 (FUC_DINA is 2 bits per D34)" % (len(self.words), f["din_a"]))
            w["DINA"] = f["din_a"]
            # the A operand of the shifter / LZC, except when a= names it (cap=)
            # - or a capture register does (ca= / cb= with cap=: din_a= is the
            # capture source only, the register operand stays as named)
            if "a" not in f and not (f.get("ca") or f.get("cb")):
                w["ASEL"] = 1
            # a load: the destination takes data-in A
            if "d" in f and "alu" not in f and "din" not in f and not f.get("wsrc"):
                w["WDPASS"] = 2
        # SH_IMM shift word: imm= is the signed shift amount and nothing else.
        # The RTL takes the window start (amount + 68) straight from IMM[6:0]
        # - no adder between the control store and the shifter stages (T7;
        # the signed-offset adder was measured at +98 LUTs, 49.5) - so no
        # other field of the word may read imm= (SF indices, FX operands,
        # the ALU immediate, write modes).
        shamt = f.get("shamt", CONSTS["SH_IMM"])
        sh_word = (f.get("shen") or f.get("wsrc")) and shamt == CONSTS["SH_IMM"]
        if sh_word:
            if "imm" not in f:
                raise AsmError("word %d: SH_IMM shift word without imm= (the shift amount)" % len(self.words))
            if f["imm"] < -68 or f["imm"] > 59:
                raise AsmError("word %d: immediate shift amount %d outside [-68, 59] (IMM[6:0] holds the window "
                               "start amount + 68; use SHREG for more)" % (len(self.words), f["imm"]))
            if (f.get("bsel") == CONSTS["BSEL_IMM"] or f.get("wd") is not None
                    or f.get("cin") in (CONSTS["CIN_SF"], CONSTS["CIN_NSF"])
                    or ("sf" in f and f["sf"][1] in (CONSTS["SFOP_XOR"], CONSTS["SFOP_AND"], CONSTS["SFOP_OR"]))
                    or f.get("fx") in (CONSTS["FX_STKWR"], CONSTS["FX_FREE"], CONSTS["FX_CC"], CONSTS["FX_TOPADJ"],
                                       CONSTS["FX_IUGO_DIV"], CONSTS["FX_IUGO_SQRT"], CONSTS["FX_IUGO_PREM"],
                                       CONSTS["FX_XCH1"], CONSTS["FX_XCH2"], CONSTS["FX_MODE"])):
                raise AsmError("word %d: imm= is the shift amount of a SH_IMM shift word and cannot feed another "
                               "field of the word" % len(self.words))
        if "imm" in f:
            if f["imm"] < -32768 or f["imm"] > 65535:
                raise AsmError("word %d: immediate %d out of range" % (len(self.words), f["imm"]))
            w["IMM"] = ((f["imm"] + 68) & 0x7F) if sh_word else (f["imm"] & 0xFFFF)
        if f.get("ims"):
            w["IMS"] = 1
        if "shamt" in f and f["shamt"] == CONSTS["SH_SHREG"] and "imm" in f:
            # the SHREG shift amount does not read IMM, so IMM may name an SF for the
            # branch condition (BC_SF / BC_NSF) or a carry-in (CIN_SF / CIN_NSF) - and
            # nothing else (2026-12-18)
            if not (0 <= f["imm"] <= 7 and (f.get("cin") in (CONSTS["CIN_SF"], CONSTS["CIN_NSF"])) or
                    0 <= f["imm"] <= 7 and f.get("cond") in (CONSTS["BC_SF"], CONSTS["BC_NSF"])):
                raise AsmError("word %d: imm= with the SHREG shift amount is only an SF index for BC_SF / BC_NSF / CIN_SF / CIN_NSF" % len(self.words))
        if "shamt" in f:
            if f["shamt"] in (CONSTS["SH_NEG_LZCN"], CONSTS["SH_ALU"]):
                raise AsmError("word %d: SH_NEG_LZCN / SH_ALU are not implemented (a count or ALU result "
                               "of the same word cannot drive the shifter at the clock period): take the "
                               "count into lzc_r or the amount into SHREG in the word before" % len(self.words))
            w["SHAMT"] = f["shamt"]
        if f.get("shen"):
            w["SHEN"] = 1
        if f.get("shfs"):
            if not f.get("shen"):
                raise AsmError("word %d: shfs without shen" % len(self.words))
            w["SHFS"] = 1
        if f.get("shstk"):
            if not f.get("shen"):
                raise AsmError("word %d: shstk without shen" % len(self.words))
            w["SHSTK"] = 1
        if f.get("mul"):
            w["MUL"] = 1
        if "fx" in f:
            w["FX"] = f["fx"]
        if "wd" in f:
            w["WDSEL"] = f["wd"]
            if f.get("amode"):
                if f["wd"] != CONSTS["WD_ASSEMBLED"]:
                    raise AsmError("word %d: amode= needs wd=WD_ASSEMBLED" % len(self.words))
                w["IMM"] = w.get("IMM", 0) | 0x10
            if f.get("raw"):
                if f["wd"] not in (CONSTS["WD_CVT32"], CONSTS["WD_CVT64"]):
                    raise AsmError("word %d: raw= needs wd=WD_CVT32 / WD_CVT64" % len(self.words))
                w["IMM"] = w.get("IMM", 0) | 0x40
        # a word that names a port-b feature and no index gets the routine's
        # default (u.stkb_default), so a test word can never fall back to
        # reading ST(0) on both ports
        if "stkb" not in f and self.stkb_default is not None and uses_port_b(f, w):
            w["STKB"] = self.stkb_default
        anyflag = False
        for k in FLAG_KEYS:
            if f.get(k):
                w[k.upper()] = 1
                anyflag = True
        if anyflag:
            if "fcond" in f:
                if nk or rk or "branch" in f:
                    raise AsmError("word %d: fcond= (flag condition) cannot be combined with a branch" % len(self.words))
                w["BCOND"] = f["fcond"]
                if not f["fcond"]:
                    raise AsmError("word %d: fcond= 0 is not a condition" % len(self.words))
                if cond:
                    raise AsmError("word %d: cond= and fcond= together" % len(self.words))
                src.append("if %s flag" % name_of("BC", f["fcond"]))
            else:
                w["FALL"] = 1                     # flags independent of the branch condition
        elif "fcond" in f:
            # without exception flags the condition is only captured into a
            # sign flag (sf=(d, SFOP_COND)): the word selects BCOND for it
            if nk or rk or "branch" in f or cond:
                raise AsmError("word %d: fcond= (flag condition) cannot be combined with a branch" % len(self.words))
            if not ("sf" in f and f["sf"][1] == CONSTS["SFOP_COND"]):
                raise AsmError("word %d: fcond= without an exception flag needs sf=(d, SFOP_COND) (the "
                               "condition is captured into a sign flag)" % len(self.words))
            w["BCOND"] = f["fcond"]
            src.append("SF%d<-%s" % (f["sf"][0], name_of("BC", f["fcond"])))
        # BC_ANYDEN / BC_DECOND read the argument on stack port b: the word
        # must select it (index code 7, or the memory operand code 6); a
        # routine-end word reads memc on port b and would test the wrong
        # register
        # (code 6 = the converted memory operand is only ever selected by a
        # routine-end word, where the fact must not be tested)
        if f.get("fcond") in (CONSTS["BC_ANYDEN"], CONSTS["BC_DECOND"]) and w.get("STKB", self.stkb_default) == 6:
            raise AsmError("word %d: fcond=BC_ANYDEN / BC_DECOND with stack port b = memc (stkb=6): the "
                           "denormal test needs the argument on port b (stkb=7 or its literal index)" % len(self.words))
        # the assembled write data is {SF[SFD], WRF[B][14:0], WRF[A][67:4]}:
        # both registers must be named explicitly
        if f.get("wd") == CONSTS["WD_ASSEMBLED"] and ("a" not in f or "b" not in f):
            raise AsmError("word %d: assembled write data without explicit a= and b=" % len(self.words))
        if f.get("wd") == CONSTS["WD_ASSEMBLED"] and "sf" in f:
            raise AsmError("word %d: sf= conflicts with the assembled write data (SFD)" % len(self.words))
        if f.get("wd") in (CONSTS["WD_F32"], CONSTS["WD_F64"]) and ("a" not in f or "b" not in f):
            raise AsmError("word %d: f32 / f64 write data without explicit a= and b=" % len(self.words))
        if "fcond" in f and w.get("FL") and 1 <= f["fcond"] <= 15:
            raise AsmError("word %d: fcond= uses cond_early and cannot test live ALU flags (FL)" % len(self.words))
        # the stack-write index flag IMM[3] and the WD mode bits IMM[6:5] /
        # IMM[7] must not be clobbered by a raw immediate
        if "imm" in f:
            need = 0
            if f.get("wd") in (CONSTS["WD_ASSEMBLED"],) and f.get("amode"):
                need |= 0x30
            if f.get("raw"):
                need |= 0x40
            if f["imm"] & need:
                raise AsmError("word %d: immediate uses bits reserved by amode= / raw= (%#x)" % (len(self.words), need))
        # consistency: a wait word must not have side effects (it is held)
        if "wait" in f and f["wait"] != CONSTS["WAIT_NONE"]:
            if "fx" in f or f.get("we") or f.get("done") or any(f.get(k) for k in FLAG_KEYS):
                raise AsmError("word %d: wait word with side effects" % len(self.words))
        # plain ALU description for the listing
        dp = []
        if ("alu" in f or "d" in f or "shen" in f or "mul" in f or "sf" in f or "fx" in f or f.get("cap")
                or any(f.get(k) for k in FLAG_KEYS)):
            if "alu" in f:
                bsrc = name_of("DIN", f["din"]) if "din" in f else name_of("BSEL", w.get("BSEL", 0))
                if f.get("bsel") == CONSTS["BSEL_IMM"]:
                    bsrc = "#%#x" % f["imm"]
                asrc = name_of("W", f.get("a", 0))
                if "din_a" in f:
                    asrc = name_of("DIN", f["din_a"])
                if f.get("ca"):
                    asrc = "CA"
                if f.get("cb"):
                    asrc = "CB"
                dp.append("%s=%s(%s,%s%s)" % (name_of("W", f["d"]) if f["d"] < 16 else name_of("IO", f["d"]) if "d" in f else "",
                                              name_of("ALU", f["alu"]), asrc,
                                              bsrc, ("," + name_of("CIN", f["cin"])) if "cin" in f else ""))
            elif "din" in f and "d" in f:
                dp.append("%s=%s" % (name_of("W", f["d"]) if f["d"] < 16 else name_of("IO", f["d"]), name_of("DIN", f["din"])))
            elif "din_a" in f and "d" in f:
                dp.append("%s=%s" % (name_of("W", f["d"]) if f["d"] < 16 else name_of("IO", f["d"]), name_of("DIN", f["din_a"])))
            elif (f.get("ca") or f.get("cb")) and "d" in f:
                dp.append("%s=%s" % (name_of("W", f["d"]) if f["d"] < 16 else name_of("IO", f["d"]), "CB" if f.get("cb") else "CA"))
            if f.get("cap"):
                dp.append("CAP%d" % f["cap"])
            if "shen" in f:
                am = name_of("SH", f.get("shamt", CONSTS["SH_IMM"]))
                if f.get("shamt", CONSTS["SH_IMM"]) == CONSTS["SH_IMM"]:
                    sv = f.get("imm", 0) & 0xFFF
                    if sv & 0x800:
                        sv -= 4096
                    am = "%d" % sv
                elif f.get("shamt") == CONSTS["SH_SF"]:
                    am = "SF%d" % (f.get("imm", 0) & 7)
                low = ("B" if not f.get("shb") else "Bmux")
                dp.append("Y={A,%s}>>%s%s" % (low, am, " FOLD" if f.get("shfs") else ""))
                if f.get("we"):
                    dp[-1] = "%s<-" % (name_of("W", f["d"]) if f["d"] < 16 else name_of("IO", f["d"])) + dp[-1]
            if f.get("mul"):
                dp.append("MA,MB<-A,B")
            if "sf" in f:
                d, op = f["sf"]
                dp.append("SF%d<-%s" % (d, name_of("SFOP", op)))
            if "fx" in f:
                dp.append("%s%s" % (name_of("FX", f["fx"]), ("[%#x]" % f["imm"]) if "imm" in f else ""))
            for k in FLAG_KEYS:
                if f.get(k):
                    dp.append(k.upper())
            if f.get("res"):
                dp.append("RES<-%s" % name_of("WD", f.get("wd", 0)))
        if f.get("done"):
            src.append("DONE")
        note = " ; ".join(x for x in (" ".join(src), " ".join(dp)) if x)
        if comment:
            note += "  ; " + comment
        if lvl:
            w["LVL"] = lvl
        word = 0
        for name, val in w.items():
            hi, lo = FIELDS[name]
            if val < 0 or val >= (1 << (hi - lo + 1)):
                raise AsmError("field %s value %d out of range (word %d)" % (name, val, len(self.words)))
            word |= val << lo
        self.words.append(word)
        self.listing.append((len(self.words) - 1, note))
        return self

    # ---------------------------------------------------------------- output
    def resolve(self):
        for idx, field, label in self.refs:
            if label not in self.labels:
                raise AsmError("undefined label %s (word %d)" % (label, idx))
            hi, lo = FIELDS[field]
            val = self.labels[label]
            self.words[idx] |= val << lo
        # NEXT defaults to the following word (the return address of a CALL)
        nw = len(self.words)
        hi, lo = FIELDS["NEXT"]
        for idx in range(nw):
            if idx not in self.explicit_next:
                self.words[idx] |= ((idx + 1) & ((1 << (hi - lo + 1)) - 1)) << lo
        # entries
        ekeys = sorted(self.entries)
        for k in ekeys:
            label, indexed = self.entries[k]
            if label not in self.labels:
                raise AsmError("entry key %#x: undefined label %s" % (k, label))
            a = self.labels[label]
            if indexed and a % 8:
                raise AsmError("indexed entry %s (key %#x) must be 8-aligned, is %d" % (label, k, a))
        # dispatch tables: every JDISP branch target must be 16-aligned
        for idx, note in self.listing:
            if "disp " in note:
                w = self.words[idx]
                hi, lo = FIELDS["BADDR"]
                base = (w >> lo) & ((1 << (hi - lo + 1)) - 1)
                if base % 16:
                    raise AsmError("word %d: dispatch target %d must be 16-aligned" % (idx, base))
        if len(self.words) > self.depth:
            raise AsmError("control store overflow: %d words" % len(self.words))
        return self

    def entry_function(self):
        self.resolve()
        ekeys = sorted(self.entries)
        out = []
        out.append("// ============================================================================")
        out.append("// fpu_entry.v - opcode -> microprogram entry address (GENERATED FILE)")
        out.append("//")
        out.append("// Generated by validation/fpu/tools/fpu_ucode.py from the microprogram source; do")
        out.append("// not edit.  Included inside module fpu80487.")
        out.append("//")
        out.append("// Key = {ESC[2:0], modrm.reg[2:0], regform}; an indexed entry adds the")
        out.append("// modrm.rm field (the entry is 8-aligned), so compact opcode groups")
        out.append("// (D9 Cx/Dx/Ex/...) get one routine per sub-opcode without decode words.")
        out.append("// ============================================================================")
        out.append("")
        out.append("function [11:0] fpu_entry;")
        out.append("    input [10:0] fop;")
        out.append("    reg [11:0] e;")
        out.append("    reg        idx;")
        out.append("    begin")
        out.append("        case ({fop[10:8], fop[5:3], (fop[7:6] == 2'b11)})")
        for k in ekeys:
            label, indexed = self.entries[k]
            out.append("            7'h%02x: begin e = 12'd%d; idx = 1'b%d; end  // %s" % (k, self.labels[label], 1 if indexed else 0, label))
        out.append("            default: begin e = 12'd%d; idx = 1'b0; end" % self.labels["illegal"])
        out.append("        endcase")
        out.append("        fpu_entry = idx ? {e[11:3], fop[2:0]} : e;")
        out.append("    end")
        out.append("endfunction")
        out.append("")
        return "\n".join(out)

    def write_hex(self, path):
        self.resolve()
        with open(path, "w") as f:
            f.write("// v2 FPU control store image: %d x %d-bit words (generated by tools/fpu_ucode.py)\n" % (self.depth, WIDTH))
            for i, w in enumerate(self.words + [0] * (self.depth - len(self.words))):
                f.write("%036x\n" % w)
                if i % 8 == 7:
                    f.write("\n")
        return len(self.words)

    def write_listing(self, path):
        self.resolve()
        lab_at = {}
        for name, a in self.labels.items():
            lab_at.setdefault(a, []).append(name)
        ent_at = {}
        for k, (label, indexed) in self.entries.items():
            ent_at.setdefault(self.labels[label], []).append("%02x%s" % (k, "+" if indexed else ""))
        with open(path, "w") as f:
            for idx, note in self.listing:
                w = self.words[idx]
                fl = "FL " if (w >> FIELDS["FL"][0]) & 1 else "   "
                f.write("%s%4d: %036x %s %s\n" % (
                    ("<%s> " % ",".join(sorted(lab_at[idx]))) if idx in lab_at else
                    (("[%s] " % ",".join(sorted(ent_at[idx]))) if idx in ent_at else ""), idx, w, fl, note))
            f.write("words used: %d of %d\n" % (len(self.words), self.depth))


# conditions / sources / write-data selects that read stack port b
_PORT_B_CONDS = None
_PORT_B_SFOPS = None
_PORT_B_DINS = None
_PORT_B_WDS = None


def _port_b_consts():
    global _PORT_B_CONDS, _PORT_B_SFOPS, _PORT_B_DINS, _PORT_B_WDS
    # (BC_NEGM / BC_FIX / BC_CARRY use SF[7], set with SFOP_EFFSUB - a port-b
    # sign source, which is in the SFOP list)
    _PORT_B_CONDS = {CONSTS[k] for k in ("BC_TBEMPTY", "BC_EFFSUB", "BC_NEFFSUB", "BC_NOSPEC",
                                         "BC_BIB", "BC_NBIB", "BC_GT", "BC_EQ", "BC_DECOND", "BC_ANYDEN")}
    _PORT_B_SFOPS = {CONSTS[k] for k in ("SFOP_SIGNB", "SFOP_NSGNB", "SFOP_EFFSUB", "SFOP_NEFFSUB",
                                         "SFOP_SGNX", "SFOP_NSGNX", "SFOP_BOP", "SFOP_NBOP")}
    _PORT_B_DINS = {CONSTS["DIN_STB_SIG"], CONSTS["DIN_STB_ES"], CONSTS["DIN_STB_ESD"]}
    _PORT_B_WDS = {CONSTS["WD_STB"], CONSTS["WD_STB_QUIET"]}


def uses_port_b(f, w):
    """True when the word reads stack port b (index must be set)."""
    if _PORT_B_CONDS is None:
        _port_b_consts()
    if f.get("cond", 0) in _PORT_B_CONDS or f.get("fcond", 0) in _PORT_B_CONDS:
        return True
    if "cls" in f and f["cls"][0]:
        return True
    if "sf" in f and f["sf"][1] in _PORT_B_SFOPS:
        return True
    if f.get("din") in _PORT_B_DINS or f.get("din_a") in _PORT_B_DINS or f.get("wd") in _PORT_B_WDS:
        return True
    # the dispatch index is a function of both operand classes
    if f.get("jdisp"):
        return True
    # the conditional add / subtract and the multiplier B operand look at port b
    if f.get("alu") in (CONSTS["ALU_ADDE"], CONSTS["ALU_SE"]):
        return True
    # compare engine (sta with stb, unless it compares with +0.0)
    if f.get("fx") == CONSTS["FX_CC"] and not (f.get("imm", 0) & 0x200):
        return True
    return False


WORD_KEYS = {"comment", "branch", "goto", "call", "call2", "call3", "call4", "ret", "ret2", "ret3", "ret4",
             "next", "cond", "fcond", "jdisp", "done", "a", "b", "d", "we", "wsrc",
             "alu", "cin", "bsel", "din", "din_a", "shb", "imm", "ims", "shamt", "shen", "shfs", "shstk", "mul",
             "sf", "stka", "stkb", "fx", "wd", "amode", "raw", "cls", "wait", "res", "fl",
             "cap", "ca", "cb"} | set(FLAG_KEYS)


def fop_key(fop):
    """Entry key of an 11-bit {ESC, modrm} opcode."""
    return ((fop >> 8) << 4) | (((fop >> 3) & 7) << 1) | (1 if (fop & 0xC0) == 0xC0 else 0)


def esc_reg_key(esc, reg, regform):
    return (esc << 4) | (reg << 1) | (1 if regform else 0)


if __name__ == "__main__":
    print("fields:", len(FIELDS), "consts:", len(CONSTS))
    for k in sorted(FIELDS):
        print("%-8s [%d:%d]" % (k, FIELDS[k][0], FIELDS[k][1]))
