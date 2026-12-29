// ============================================================================
// fpu_def.v - shared defines for the 80487 FPU implementation (v2, microcoded)
//
// Status/control word layout, condition-code positions, RAM/DSP attributes
// and the microinstruction field positions of the microcoded core.
//
// The microinstruction field positions are the single source of truth for
// the RTL and for tools/fpu_isa.py (the assembler parses this file at
// start-up, so the two can never disagree).
// ============================================================================

`ifndef FPU_DEF_V
`define FPU_DEF_V

// ---------------------------------------------------------------- status word
`define SW_IE       0       // invalid operation
`define SW_DE       1       // denormalized operand
`define SW_ZE       2       // zero divide
`define SW_OE       3       // overflow
`define SW_UE       4       // underflow
`define SW_PE       5       // precision (inexact)
`define SW_SF       6       // stack fault (80487)
`define SW_ES       7       // error summary
`define SW_C0       8
`define SW_C1       9
`define SW_C2       10
`define SW_TOP      13:11
`define SW_C3       14
`define SW_B        15      // busy (mirrors ES on the 80487)

// ---------------------------------------------------------------- control word
`define CW_IM       0       // invalid op mask
`define CW_DM       1       // denormal mask
`define CW_ZM       2       // zero divide mask
`define CW_OM       3       // overflow mask
`define CW_UM       4       // underflow mask
`define CW_PM       5       // precision mask
`define CW_PC       9:8     // precision control (00=24b 10=53b 11=64b)
`define CW_RC       11:10   // rounding control (00=nearest 01=down 10=up 11=chop)

// rounding modes (CW_RC decode)
`define RC_RN       2'd0    // nearest even
`define RC_RD       2'd1    // down
`define RC_RU       2'd2    // up
`define RC_RZ       2'd3    // toward zero (chop)

// ---------------------------------------------------------------- tag word
`define TAG_VALID   2'd0
`define TAG_ZERO    2'd1
`define TAG_SPECIAL 2'd2
`define TAG_EMPTY   2'd3

// ---------------------------------------------------------------- misc constants
`define QNAN_INDEF  80'hFFFF_C000_0000_0000_0000
`define CW_RESET    16'h037F
// A control-word load (FLDCW, FLDENV, FRSTOR) keeps the 387/486 convention that Bochs and
// 86Box implement: bits 7 and 13..15 are reserved and read 0; bit 6, the 8087's infinity
// control that the 387 dropped, always reads 1 - as it does after FNINIT (037Fh).
`define CW_LOAD(x)  (((x) & 16'h1F3F) | 16'h0040)

// ---------------------------------------------------------------- DSP inference
`ifdef SYNTHESIS
    `ifdef ALTERA_RESERVED_QUARTUS
        `define FPU_DSP (* multstyle = "dsp" *)
    `elsif XILINX
        `define FPU_DSP (* use_dsp = "yes" *)
    `else
        `define FPU_DSP (* use_dsp = "yes" *)
    `endif
`else
    `define FPU_DSP
`endif

// ---------------------------------------------------------------- RAM style
// Both spellings are kept: Quartus reads ramstyle, Vivado ram_style; each tool ignores
// the other's attribute.
// Control store (two block RAMs, fpu_seq.v) and operand file: block RAM.  The Xilinx
// value is "block" - not a Quartus one (Quartus 20.1 rejects it and AUTO happens to choose
// M10K), so the Quartus branch says M10K (the Cyclone V block RAM; 5CSEBA6 / 5CSEMA6: the
// MiSTer DE10-Nano, the skill target).
// Stack file and working register file: distributed RAM - LUTRAM on Xilinx (416 LUTs),
// MLAB on Cyclone V.  Quartus infers an asynchronous-read MLAB only with no_rw_check in
// the ramstyle (otherwise the logic is uninferred "due to unsupported read-during-write
// behaviour" and becomes registers and 8:1 / 16:1 multiplexers: 4,096 registers, 900 ALMs
// more).  A read of the address written at the same edge returns the old value as in the
// RTL: the cell changes at the clock edge and the read port is asynchronous (checked with
// the Quartus atom models).  The working register file's read address is
// the microinstruction register itself: a keep-attributed wire in front of it
// (fpu_core.v) keeps Quartus from absorbing that register into the RAM - otherwise the
// control store loses its output register and becomes logic.
`ifdef ALTERA_RESERVED_QUARTUS
    `define FPU_RAM_DIST (* ramstyle = "mlab, no_rw_check" *)
    `define FPU_RAM_BLOCK (* ramstyle = "M10K" *)
`else
    `define FPU_RAM_DIST (* ram_style = "distributed" *)
    `define FPU_RAM_BLOCK (* ram_style = "block" *)
`endif

// ================================================================ v2 microcode
// Microinstruction word: 144 bits (16 x RAMB36 in the 4K x 9 configuration,
// expanded from 2K in Step 12 by reclaiming 2 bits from constant-zero DINA[4:2]),
// horizontal, one word per cycle.  Every word is also the next-address
// control of its own stream (NEXT is the fall-through address; BCOND selects
// the condition of BADDR / the link registers on a CALL / RET).
`define FUC_NEXT      11:0     // fall-through address (LINK value on CALL)
`define FUC_BADDR     23:12    // branch target
`define FUC_BLINK     24       // branch target is the link register of FUC_LVL
`define FUC_BCOND     31:25    // condition select of the branch (FUC_BREN) and of the flag bits (0 = flags always)
`define FUC_CALL      32       // LINK[LVL] <- NEXT, next <- BADDR (when cond)
`define FUC_JDISP     33       // taken branch: next <- BADDR + dispatch index (DIDX)
`define FUC_FL        34       // this word's ALU result feeds the flags (the shifter has no flags)
`define FUC_AADR      38:35    // WRF read port A
`define FUC_BADR      42:39    // WRF read port B
`define FUC_DADR      47:43    // destination 1: 0..15 WRF, 16..31 I/O registers
`define FUC_CAP       49:48    // capture registers (49.4): 1 CA <- data-in A, 2 CB <- data-in B, 3 both
`define FUC_WDPASS    51:50    // write data = data-in multiplexer B (1) / A (2) instead of the ALU / shifter
                                // result: a load from the stack ports / memory operand into a register
`define FUC_WE        52       // write destination 1
`define FUC_ASEL2     53       // A operand select, second bit (with FUC_ASEL): 0 = WRF[A] / data-in A,
                                // 1 = capture register CA / CB
`define FUC_WSRC      54       // 0: dest 1 = ALU, dest 2 = shifter; 1: dest 1 = shifter, dest 2 = ALU
`define FUC_ALUOP     58:55    // ALU operation
`define FUC_CIN       61:59    // carry / borrow-in select (SF[IMM[2:0]] for CIN_SF / CIN_NSF)
`define FUC_BSEL      65:62    // ALU B input (also the shifter low word with FUC_SHB)
`define FUC_DINSEL    70:66    // data-in source, B side (BSEL = DIN)
`define FUC_DINA      72:71    // data-in source, A side (codes 0..3 only per D34: STA/STB SIG/ESD)
                                // bit 73 spare
`define FUC_ASEL      74       // A operand select, first bit (see FUC_ASEL2); the LZC follows the A operand
`define FUC_SHB       75       // shifter low word = ALU B input (instead of WRF[B])
`define FUC_IMM       91:76    // immediate (16 bits)
`define FUC_IMS       92       // immediate sign extension
`define FUC_SHAMT     95:93    // shift amount source: IMM[6:0] = window start (amount -68..59, stored + 68; the only
                                // use of IMM in the word), SHREG (12-bit register, stored with its window starts; IMS:
                                // left shift of the A operand), -LZC of the previous word (stored biased), SF[IMM[2:0]] ? 1 : 0;
                                // 2 and 5 reserved
`define FUC_SHEN      96       // update shifter output register Y and JAM
`define FUC_SHFS      97       // sticky fold: Y[0] <- Y[0] | JAM
`define FUC_SHSTK     98       // STK <- STK | JAM
`define FUC_MUL       99       // multiplier operand registers MA / MB <- A[67:4] / B[67:4]; PROD <- MA * MB
                                  // is valid from the second word after this one (the operands are
                                  // registered: the DSP array is not behind the operand multiplexers, 49.4)
`define FUC_SFD       102:100  // sign-flag destination
`define FUC_SFOP      107:103  // sign-flag source
`define FUC_STKA      110:108  // stack read port a index (TOP-relative, 7 = fop[2:0])
`define FUC_STKB      113:111  // stack read port b index (TOP-relative, 7 = fop[2:0] or the
                               // converted memory operand for memory forms, 6 = memory operand)
`define FUC_FX        118:114  // side-effect operation
`define FUC_WDSEL     123:119  // stack write data select
`define FUC_CLS       129:124  // {port, class[2:0], test[1:0]} operand-class test
`define FUC_LVL       131:130  // call level: link register used by CALL and BLINK
`define FUC_WAIT      132      // hold this word until the iterative unit is idle
`define FUC_DONE      133      // last word of the command
`define FUC_RES       134      // result port <- WDATA
// exception flags raised by this word when its condition (BCOND; 0 = always) is true
`define FUC_FIE       135
`define FUC_FPE       136
`define FUC_FUE       137
`define FUC_FOE       138
`define FUC_FZE       139
`define FUC_FDE       140
`define FUC_FFLAGS    141      // PE <- SF1 ; UE <- SF1 & SF2 & ~(SF2 & UM & ~SF4 & SF5 & SF3)
`define FUC_BREN      142      // branch enable: the word branches (BADDR, CALL, link register) when its condition is true
`define FUC_FALL      143      // the exception flag bits of the word are raised unconditionally (FUC_BCOND
// The control store is built as two block RAMs split by consumer (fpu_seq.v): the fields
// the sequencer, the stack ports and the top-level control read - NEXT..FL, IMM / IMS,
// STKA..FX, CLS..FALL - form store_a, the datapath fields store_b.  The field macros
// above are bit ranges; these are the plain bit numbers the split needs.
`define FUC_SA_IMM_LO   76       // IMM low bit
`define FUC_SA_STKA_LO  108      // STKA low bit
`define FUC_SA_FX_HI    118      // FX high bit
`define FUC_SA_CLS_LO   124      // CLS low bit
`define FUC_SB_AADR_LO  35       // AADR low bit (first store_b field)
`define FUC_SB_SHB_HI   75       // SHB (last bit of it)
`define FUC_SB_SHAMT_LO 93       // SHAMT low bit (second store_b field)
`define FUC_SB_SFOP_HI  107      // SFOP high bit
`define FUC_SB_WDSEL_LO 119      // WDSEL low bit (third store_b field)
`define FUC_SB_WDSEL_HI 123      // WDSEL high bit
                               // then belongs to the branch); otherwise they follow the word's condition

// ALU operations
`define ALU_A         4'd0     // pass A
`define ALU_ADD       4'd1     // A + B + c
`define ALU_SUB       4'd2     // A - B - borrow
`define ALU_RSUB      4'd3     // B - A - borrow
`define ALU_AND       4'd4
`define ALU_OR        4'd5
`define ALU_XOR       4'd6
`define ALU_NOR       4'd7     // ~(A | B)
`define ALU_NOT       4'd9     // ~A                (not implemented, R6: the assembler rejects it)
`define ALU_B         4'd10    // pass B
`define ALU_ADDE      4'd11    // A - B when SF[7] (effective subtraction flag) is set, else A + B
`define ALU_SE        4'd12    // A + B when SF[7] is set, else A - B   (not implemented, R6)
`define ALU_BCDADJ    4'd13    // add 3 to every BCD nibble >= 5        (not implemented, R6)
`define ALU_DBLBCD    4'd14    // 2 * BCDADJ(A)  (double-dabble step)
`define ALU_ZERO      4'd15    // 0

// carry-in select
`define CIN_0        3'd0
`define CIN_1        3'd1
`define CIN_C        3'd2     // carry flag
`define CIN_B        3'd3     // borrow flag (~carry)
`define CIN_SF       3'd4     // SF[IMM[2:0]]
`define CIN_NSF      3'd5     // ~SF[IMM[2:0]]
`define CIN_JAM      3'd6     // JAM flag
`define CIN_STK      3'd7     // STK flag

// B select
`define BSEL_RB       4'd0
`define BSEL_Y        4'd1     // shifter output register
`define BSEL_PLO      4'd2     // product low  (PROD[63:0]  at [67:4])
`define BSEL_PHI      4'd3     // product high (PROD[127:64] at [67:4])
`define BSEL_IMM      4'd4
`define BSEL_DIN      4'd5
`define BSEL_LSB     4'd6     // round increment of CW.PC: 1 << LSB (bit 4 / 15 / 44)
`define BSEL_PCMASK   4'd7     // bits 67..LSB of the CW.PC precision set
`define BSEL_PL0     4'd8     // product low  half as a plain integer in [63:0] ({4'b0, prod[63:0]}): the
                                // f128 256-bit frame keeps its limbs in [63:0], where a carry-out of
                                // bit 63 lands in the spare nibble [67:64] instead of leaving the word
`define BSEL_PH0     4'd11    // product high half as a plain integer in [63:0] ({4'b0, prod[127:64]})
`define BSEL_CA       4'd9     // capture register CA (at [67:4])
`define BSEL_CB       4'd10    // capture register CB

// data-in sources
`define DIN_STA_SIG   5'd0     // {sta[63:0], 4'b0}: stack port a significand as a frame
`define DIN_STA_ESD   5'd1     // {53'b0, (denormal/pden ? 1 : sta exp)}: effective exponent of port a (codes 0..3 keep DINA[4:2]==0)
`define DIN_STB_SIG   5'd2
`define DIN_STB_ESD   5'd3     // {53'b0, (denormal/pden ? 1 : stb exp)}: effective exponent of port b
`define DIN_OF_LO     5'd4     // {sig[63:0], 4'b0}
`define DIN_OF_HI     5'd5
`define DIN_OF_ES     5'd6     // {32'b0, sign, exp[31:0]}
`define DIN_OF_EXP    5'd7     // {53'b0, exp[14:0]}
`define DIN_MEM_LO    5'd8     // {4'b0, mem[63:0]}
`define DIN_MEM_HI    5'd9     // {52'b0, mem[79:64]}
`define DIN_MEM_SX32  5'd10    // sign-extended mem[31:0]
`define DIN_MEM_SX64  5'd11    // sign-extended mem[63:0]
`define DIN_MEM_SX16  5'd12    // sign-extended mem[15:0]
`define DIN_LOOP      5'd13    // {60'b0, loop counter}
`define DIN_LZC       5'd14    // {61'b0, LZC register}
`define DIN_IUQ_LO    5'd15    // iu_q[67:0]
`define DIN_IUQ_HI    5'd16    // iu_q[135:68]
`define DIN_IUR_LO    5'd17    // iu_r[67:0]
`define DIN_IUR_HI    5'd18    // iu_r[135:68]
`define DIN_PCLOW     5'd19    // bits (LSB-1)..0 set: the positions below the CW.PC precision
`define DIN_MEM_F32   5'd20    // {1'b1, mem[22:0], 40'd0} at [67:4]: f32 significand as a frame
`define DIN_MEM_F64   5'd21    // {1'b1, mem[51:0], 11'd0} at [67:4]: f64 significand as a frame
`define DIN_MEM_E32   5'd22    // {53'b0, e32}: exponent of a normal f32 operand in ext80 scale
`define DIN_MEM_E64   5'd23    // {53'b0, e64}: exponent of a normal f64 operand in ext80 scale
`define DIN_SHREG     5'd24    // sign-extended shift-amount register
`define DIN_MEM_F32F  5'd25    // {45'b0, mem[22:0]}: f32 fraction (denormals)
`define DIN_MEM_F64F  5'd26    // {16'b0, mem[51:0]}: f64 fraction (denormals)
`define DIN_STA_ES    5'd27    // {53'b0, sta[78:64]}: raw exponent of port a (unused under Bochs pden exp=1)
`define DIN_STB_ES    5'd28    // ... port b
`define DIN_FOP       5'd29    // {57'b0, q_fop[10:0]}: opcode of the command
`define DIN_ONE       5'd30    // 1.0: integer bit (1 << 67)
`define DIN_ONES64    5'd31    // 64 significand bits set (bits 67:4)

// shift amount sources (12-bit signed: window start = amount + 68 in V = {A, B})
`define SH_IMM        3'd0     // IMM[6:0] = the window start itself (the signed amount -68..59 + 68,
                                // stored by the assembler; no adder in front of the shifter)
`define SH_SHREG      3'd1     // shift-amount register: right shift of the low word by SHREG; with IMS: left shift of the high word by SHREG
`define SH_ALU        3'd2     // reserved, NOT implemented (no shift): the ALU result of the same word
                                // cannot drive the shifter inside the clock period (49.4)
`define SH_NEG_LZC    3'd3     // -(leading-zero count of the A operand of the previous word)
`define SH_SF         3'd4     // SF[IMM[2:0]]: shift right by 1 when the sign flag is set (else no shift)
`define SH_NEG_LZCN   3'd5     // reserved, NOT implemented (no shift): the leading-zero count of the same
                                // word cannot drive the shifter inside the clock period (49.4)

// sign-flag sources
`define SFOP_0        5'd0     // hold (no update)
`define SFOP_1        5'd1
`define SFOP_Z        5'd2     // zero flag
`define SFOP_NZ       5'd3
`define SFOP_S        5'd4     // sign flag (bit 67)
`define SFOP_NS       5'd5
`define SFOP_C        5'd6     // carry flag
`define SFOP_NC       5'd7
`define SFOP_JAM      5'd8
`define SFOP_NJAM     5'd9
`define SFOP_STK      5'd10
`define SFOP_ANY4     5'd11    // SF[SFD] | (|A[3:0]): inexact, bits below the 64-bit significand
`define SFOP_SIGNA    5'd12    // stack port a sign
`define SFOP_SIGNB    5'd13    // stack port b sign
`define SFOP_SIGNOF   5'd14    // operand file sign
`define SFOP_XOR      5'd15    // SF[IMM[5:3]] ^ SF[IMM[2:0]]
`define SFOP_AND      5'd16    // SF[IMM[5:3]] & SF[IMM[2:0]]
`define SFOP_BOP     5'd17    // effective sign of operand b: stack port b sign ^ subtract mode
`define SFOP_OR       5'd18
`define SFOP_NBOP    5'd19    // ~(effective sign of operand b)
`define SFOP_COND     5'd20    // value of the BCOND-selected condition
`define SFOP_SGNX     5'd21    // sign a ^ sign b
`define SFOP_NSGNX    5'd22
`define SFOP_CLR      5'd23    // clear (SF[SFD] <- 0)
`define SFOP_RPE      5'd26    // round-pack entry: SF1 = inexact (like SFOP_ANY), SF2 = 0, SF6 = 0
`define SFOP_RUP      5'd24    // round increment decision (see BC_RUP)
`define SFOP_ANY      5'd25    // |A[LSB-1:0] (inexact at the CW.PC precision)
`define SFOP_MEMS     5'd27    // memory operand sign bit (format by the command)
`define SFOP_NSGNB    5'd28    // ~sign b
`define SFOP_EFFSUB   5'd29    // effective subtraction: sign a ^ sign b ^ subtract mode
`define SFOP_NEFFSUB  5'd30
`define SFOP_RDD      5'd31    // CW.RC == round down (sign of an exact zero of a subtraction)

// side-effect operations (FX)
`define FX_NONE       5'd0
`define FX_STKWR      5'd1     // stack[TOP+IMM[2:0]] <- WDATA, tag, TOP unchanged
`define FX_PUSH       5'd2     // stack[TOP-1] <- WDATA, tag, TOP-1
`define FX_POP        5'd3     // tag[TOP] := EMPTY, TOP+1
`define FX_POP2       5'd4     // tag[TOP], tag[TOP+1] := EMPTY, TOP+2
`define FX_FREE       5'd5     // tag[TOP+IMM[2:0]] := EMPTY
`define FX_STACKFAULT 5'd6     // IE + SF + C1
`define FX_CC         5'd7     // {C3,C2,C1,C0} <- source IMM[7:4] (CCSRC_*)
`define FX_TOPADJ     5'd8     // TOP <- TOP + IMM[1:0] (1: +1, 2: -1)
`define FX_CWLD       5'd9     // CW <- mem[15:0]
`define FX_INIT       5'd10    // FNINIT
`define FX_CLEX       5'd11    // FNCLEX
`define FX_OFWR       5'd12    // operand file write (address IO_OFW)
`define FX_IUGO_DIV   5'd13    // start iterative unit: division, IMM[7:0] steps, remainder folded into the last quotient bit
`define FX_IUGO_SQRT  5'd14    // ... square root
`define FX_IUGO_PREM  5'd15    // ... division without quotient folding (FPREM); IMM[12]: R low word cleared at start
`define FX_C2         5'd16    // SW.C2 <- 1
`define FX_RES_CW     5'd17    // result port <- {64'b0, cw}
`define FX_RES_SW     5'd18    // result port <- {64'b0, sw}
`define FX_C1         5'd19    // SW.C1 <- 1
`define FX_C1CLR      5'd20    // SW.C1 <- 0
`define FX_XCH1       5'd21    // exchange, first half: tmp <- stack[TOP+idx], stack[TOP+idx] <- ST(0) (tags unchanged)
`define FX_XCH2       5'd22    // exchange, second half: stack[TOP] <- tmp (tags unchanged)
`define FX_MEMC       5'd23    // memc <- WDATA: converted memory operand (stack port code 6)
`define FX_MODE       5'd24    // routine modes for the rest of the command: IMM[0] = subtract,
                               // IMM[1] = swap (stack port a = ST(i) / memory operand,
                               // port b = ST(0)), IMM[3:2] = destination of the result
                               // (0: ST(0), 1: ST(i), 2: ST(i) + pop); cleared when a
                               // command is accepted.  (IMM[4] was the dispatch mode D21 until the
                               // unsupported-encoding re-baselining, 49.8: unnormals / pseudo-NaN /
                               // pseudo-infinity are invalid operands, DIDX_UNSA / UNSB)
                               // IMM[6:5] = rounding-precision override for the core (steps 9/11): the
                               // round logic of the core (BSEL_LSB / PCMASK, DIN_PCLOW, BC_RUP /
                               // BC_ANY, SFOP_RUP / ANY) works at the CW.PC position; 01 = 24 bits
                               // (FST(P) m32), 10 = 53 bits (FST(P) m64), 11 = 64 bits (f128_to_extF80),
                               // 00 = CW.PC.
                               // IMM[7] = result delivery of the LOG / EXP transcendental family
                               // (F2XM1, FYL2X, FYL2XP1): the core's round logic is forced to
                               // RC = RZ (sticky until the end of the command; all other IMM
                               // bits of every later FX_MODE word stay effective).  The 80487
                               // truncates these results from a 68-bit internal significand that
                               // was rounded to nearest - the microcode performs that rounding
                               // (r68 in fpu_trans_ucode.py) before the extract.
`define FX_END        5'd25    // last word of an arithmetic routine: stack write of WDATA to the
                               // destination selected by FX_MODE (with the pop), result port <- WDATA, done.
                               // Suppressed when the command raised an unmasked IE, ZE or DE
                               // (80387 PRM 3.2.2-3.2.4 / Bochs ferr.cc)
`define FX_STEND      5'd26    // last word of a store routine (FST(P) m32/m64, FIST(P) m16/m32/m64):
                               // pops the stack iff destination mode is pop (IMM[3:2] = 2) AND no
                               // unmasked IE / DE / OE / UE was raised (unmasked PE still pops)
`define FX_PUSHA      5'd27    // arithmetic push (FXTRACT): suppressed by unmasked IE / ZE / DE;
                               // FX_PUSH (loads) is suppressed by unmasked IE only (Intel SDM FLD)

// Routine modes (FX_MODE, cleared at command acceptance):
//   result destination - FX_END writes WDATA to ST(0) (0) or ST(i) (1, 2)
//              and pops (2),
//   subtract - ALU_SE subtracts, the "effective sign of b" sign-flag sources
//              (SFOP_BOP / SFOP_NBOP) and the operand passes with mode 2 or
//              the infinity form (IMM[4]) invert the sign;
//   swap     - the stack ports exchange their roles for index code 0 / 7:
//              port a reads ST(i) or the memory operand, port b reads ST(0).
//
// Nested micro-subroutines: FUC_LVL selects the link register of a CALL
// (where NEXT is stored) and of a RET (0 = LINK, 1 = LINK2, 2 = LINK3,
// 3 = LINK4).  Routines are called with call / call2 / call3 / call4 and
// return with ret / ret2 / ret3 / ret4 at the same level.
//
// Exception flags: FUC_FIE .. FUC_FDE set the status-word bit.  With
// FUC_FALL (the default the assembler emits) they are unconditional and
// BCOND belongs to the branch; otherwise they are raised when the condition
// selected by BCOND is true (BCOND = 0: always) - the assembler's fcond=.
// FUC_FFLAGS raises PE / UE from the sign flags of the round routine
// (SF1 inexact, SF2 tiny, SF3 unrounded round-up, SF4 deep, SF5 all ones).
// Any FX may be combined with them.
//
// condition-code sources (IMM[7:4] of FX_CC)
`define CCSRC_IMM     4'd0     // {C3,C2,C1,C0} <- IMM[3:0]
`define CCSRC_CMP     4'd1     // compare unit (FCOM family on sta/stb)
`define CCSRC_FXAM    4'd2     // FXAM classification of sta ({C3,C2,C1,C0})
`define CCSRC_IU      4'd3     // {C3,C1,C0} <- iu_q[2], iu_q[1], iu_q[0]  (C2 = 0)
`define CCSRC_SF      4'd4     // {C3,C2,C1,C0} <- SF[3:0]

// compare-engine operand select (IMM[9] of the FX_CC word with CCSRC_CMP)
`define CMPB_STB       1'b0     // compare sta with stb
`define CMPB_ZERO      1'b1     // compare sta with +0.0 (FTST)

// stack write data select.  IMM[6:5] is the write mode for the operand
// passes WD_STA / WD_STB: 0 = as is, 1 = infinity form {sign, 7FFF, 1.0}
// (the sign is inverted when IMM[4] is set), 2 = as is with the sign
// inverted, 3 = as is with the sign := IMM[4].
// (IMM[3] stays the dynamic-stack-index flag of the write side effects.)
// WD_ZERO takes its sign from SF[SFD]; WD_PZERO is always +0.0.
// WD_ASSEMBLED = {SF[SFD], WRF[B][14:0], WRF[A][67:4]}; with IMM[5:4] = 01
// ("amode") the significand is masked to CW.PC, a zero significand gets
// exponent 0, the underflow mode (SF2 & UM) takes the integer bit as the
// exponent field and a tiny result with UM clear gets e + 0x6001.
`define WD_ASSEMBLED  5'd0
`define WD_STA        5'd1
`define WD_STB        5'd2
`define WD_MEM        5'd3     // memory operand as ext80 (FLD m80)
`define WD_CVT32      5'd4     // f32 -> ext80 of the memory operand: normal, zero, denormal (normalised),
                               // infinity, NaN (payload kept; the quiet bit is forced unless IMM[6] = 1:
                               //   the arithmetic / compare memory forms keep a signalling NaN signalling,
                               //   so the routine's NaN handling raises IE - the 486 converts like FLD, 49.8)
`define WD_CVT64      5'd5     // f64 -> ext80, the same (IMM[6] as above)
`define WD_PZERO      5'd6     // +0.0
`define WD_STA_QUIET  5'd8     // sta with the quiet-NaN bit set
`define WD_STB_QUIET  5'd9     // stb with the quiet-NaN bit set
`define WD_XTMP       5'd10    // exchange temp
                               // (5'd11 = WD_CVT64R, the m64 operand rounded to 24 bits at CW.PC = 24,
                               //  retired 2026-12-07: the operand conversion is exact, PC rounds results
                               //  only - 80387 PRM 2.1.3; the pre-v2 rounding was a double rounding, 51.5)
`define WD_OF80       5'd12    // operand file entry as ext80: {sign, exp[14:0], sig[63:0]}
`define WD_QNAN       5'd13    // x87 QNaN indefinite
`define WD_ZERO       5'd14    // {SF[SFD], 79'd0}
`define WD_CC         5'd15    // {76'd0, codes of the selected CC source (IMM[7:4])}
`define WD_F32        5'd16    // right-justified f32 result {SF[SFD], WRF[B][7:0], WRF[A][66:44]}
`define WD_F64        5'd17    // right-justified f64 result {SF[SFD], WRF[B][10:0], WRF[A][66:15]}
`define WD_IUCC       5'd18    // {77'd0, iu_q[2:0]}: FPREM condition codes C3 C1 C0 (C2 = 0)
`define WD_STA_NEG    5'd19    // stack port a with the sign inverted (FCHS)
`define WD_STB_NEG    5'd20    // stack port b with the sign inverted

// wait resources (FUC_WAIT): a WAIT word is held, not executed, until the
// resource is ready
`define WAIT_NONE     1'd0
`define WAIT_IU       1'd1     // iterative unit busy

// operand classes (value-based decodes of the two stack ports; the tag is
// tested separately with BC_TAEMPTY / BC_TBEMPTY).  NORM = 0 so that
// "needs special handling" is the single test CLT_GE with code 1.
`define CLS_NORM      3'd0     // exp != 0/0x7FFF, integer bit set
`define CLS_SNAN      3'd1     // exp == 0x7FFF, int bit set, fraction != 0, quiet bit clear
`define CLS_QNAN      3'd2     // ... quiet bit set
`define CLS_INF       3'd3     // exp == 0x7FFF and not a NaN (incl. the pseudo-NaN / pseudo-infinity forms
                                // without the integer bit - the dispatch classes them unsupported)
`define CLS_ZERO      3'd4     // exp == 0 and significand == 0
`define CLS_DEN       3'd5     // exp == 0, significand != 0 (incl. pseudo-denormals)
`define CLS_UNN       3'd6     // exp != 0/0x7FFF, integer bit clear (unnormal)

// class tests (FUC_CLS[1:0])
`define CLT_EQ        2'd0     // class == code
`define CLT_GE        2'd1     // class >= code
`define CLT_LT        2'd2     // class <  code
`define CLT_NAN       2'd3     // class is SNAN or QNAN (code ignored)

// dispatch index DIDX of the operand classes (FUC_JDISP): next = BADDR + DIDX
`define DIDX_NONE     4'd0     // both operands normal numbers
`define DIDX_NANA     4'd1
`define DIDX_NANB     4'd2
`define DIDX_INFA     4'd3
`define DIDX_INFB     4'd4
`define DIDX_ZERA     4'd5
`define DIDX_ZERB     4'd6
`define DIDX_DNA      4'd7     // a denormal / unnormal, b normal
`define DIDX_DNB     4'd8     // b denormal / unnormal, a normal
`define DIDX_DNAB     4'd9     // both
`define DIDX_UNSA     4'd10    // a unsupported (exponent field non-zero, integer bit clear: unnormal,
                               // pseudo-NaN, pseudo-infinity): invalid operand, 49.8
`define DIDX_UNSB     4'd11    // b unsupported
// 12..15 reserved

// conditions (FUC_BCOND): with FUC_BREN the word branches when the condition
// is true (code 0: never); the exception flag bits of a word are raised when
// its condition is true (code 0: always)
//
// Codes 1..15 are the "late" conditions: they depend on the result of the
// word's own ALU operation (FL) or on the round bits of its A operand.  They
// are the only conditions that pass through the datapath, so they get their
// own small multiplexer (cond_late in the top) and the path from the flags to
// the next address is a few logic levels.  Every other condition (16..126) is
// a function of registers, control-word bits or stack-port operand bits only
// and is selected early.
`define BC_ALWAYS     7'd127   // constant true
`define BC_Z         7'd1
`define BC_NZ        7'd2
`define BC_S         7'd3     // sign flag
`define BC_NS        7'd4
`define BC_C         7'd5     // carry / no-borrow flag
`define BC_NC        7'd6
`define BC_RUP       7'd7    // round increment needed: A[LSB-1:0] = {G,R,S}, sign SF[0], CW.RC
`define BC_NRUP      7'd8
`define BC_ANY       7'd9    // |A[LSB-1:0] : inexact at the CW.PC precision
`define BC_NANY      7'd10
`define BC_ZS        7'd11    // Z or S flag: the last ALU result was <= 0 (tiny exponent test)
`define BC_ADJ       7'd12    // C or NS flag: the last ALU result needs a carry / cancellation fix
`define BC_NEGM      7'd13    // effective subtraction with a borrow: the result frame is negative
`define BC_NEGM      7'd13    // SF[7] (effective subtraction) with a borrow: the result frame is negative
`define BC_FIX       7'd14    // the result frame needs a fix: bit 67 clear, or a carry out of an addition
                                // (BC_CARRY tells the two apart inside the fix path; SF[7] = effective
                                // subtraction flag, set with SFOP_EFFSUB one word before)
`define BC_CARRY     7'd15    // carry out of an effective addition (the frame must shift right)
`define BC_JAM       7'd16
`define BC_NJAM      7'd17
`define BC_STK       7'd18
`define BC_NSTK      7'd19
`define BC_LZ0       7'd20    // A operand of the previous word was all zero
`define BC_NLZ0      7'd21
`define BC_RN        7'd22    // CW.RC = nearest even
`define BC_RD        7'd23
`define BC_RU        7'd24
`define BC_RZ        7'd25
`define BC_PC24      7'd26
`define BC_PC53      7'd27
`define BC_PC64      7'd28
`define BC_UM        7'd29    // underflow unmasked
`define BC_OM        7'd30    // overflow unmasked
`define BC_PM        7'd31    // precision unmasked
`define BC_IM        7'd32    // invalid unmasked
`define BC_DM        7'd33    // denormal unmasked
`define BC_ZM        7'd34    // zero-divide unmasked
`define BC_CLS       7'd35    // operand-class test true
`define BC_NCLS      7'd36
`define BC_GT        7'd37    // |sta| > |stb| (magnitude comparator)
`define BC_EQ        7'd38    // |sta| == |stb|
`define BC_IURZ      7'd39    // iterative unit remainder == 0
`define BC_NIURZ     7'd40
`define BC_SF        7'd41    // SF[IMM[2:0]] == 1
`define BC_NSF       7'd42
`define BC_IUBUSY    7'd43    // iterative unit running
`define BC_M32FAST   7'd44    // m32 operand: normal or zero (fast converter path)
`define BC_M32SPEC   7'd45    // m32 operand: exponent 0xFF
`define BC_M32DEN    7'd46    // m32 operand: denormal
`define BC_M64FAST   7'd47    // m64 operand: normal or zero
`define BC_M64SPEC   7'd48    // m64 operand: exponent 0x7FF
`define BC_M64DEN    7'd49    // m64 operand: denormal
`define BC_MEMSIGN   7'd50    // memory operand sign bit (format by the command)
`define BC_NMEMSIGN  7'd51
`define BC_M32SNAN   7'd52    // m32 operand: NaN with the quiet bit clear
`define BC_M64SNAN   7'd53    // m64 operand: NaN with the quiet bit clear
`define BC_M32INF    7'd54    // m32 operand: infinity
`define BC_M64INF    7'd55    // m64 operand: infinity
`define BC_AIB       7'd56    // stack port a integer bit (significand bit 63)
`define BC_BIB       7'd57    // stack port b integer bit
`define BC_NAIB      7'd58
`define BC_NBIB      7'd59
`define BC_TAEMPTY   7'd60    // tag of stack port a register == EMPTY
`define BC_TBEMPTY   7'd61    // tag of stack port b register == EMPTY
`define BC_EFFSUB    7'd62    // effective subtraction: sign a ^ sign b ^ subtract mode
`define BC_NEFFSUB   7'd63
`define BC_NOSPEC    7'd64    // DIDX == 0 (both operands normal numbers)
                               // (7'd65 BC_M64INEX, 7'd68 BC_R24, 7'd69 BC_NR24 - the 24-bit operand
                               //  rounding of m64 operands at CW.PC = 24 - retired with WD_CVT64R)
`define BC_UFLM      7'd66    // underflow mode: SF[2] & CW.UM
`define BC_SPEC      7'd67    // an operand is not a normal number (DIDX != 0)
`define BC_EBLT       7'd70    // exponent of stack port a < exponent of stack port b (unsigned; hardwired
                                // comparator - the operands need not be in a register first)
`define BC_EBGE       7'd71
`define BC_TINYB      7'd72    // WRF[B] as a signed working exponent is <= 0 (bit 67 set, or zero): the
                                // round-pack entry test; the operand is read on the WRF B port
`define BC_NTINYB     7'd73
`define BC_ANYDEN     7'd74    // a denormal source operand on either port (exponent field 0, non-zero
                               // significand; for a memory operand the raw m32 / m64 encoding): the DE
                               // flag word of a result path whose operands cannot be NaN (49.8)
`define BC_DECOND     7'd75    // compare DE condition: no NaN operand (unsupported included) and a
                               // denormal operand - extF80_compare.cc (49.8)
`define BC_AUNSUP     7'd76    // stack port a holds an unsupported encoding (unnormal / pseudo-NaN /
                               // pseudo-infinity) - unary invalid-operand test (step 9)
`define BC_A7FFF      7'd77    // exponent field of stack port a is 0x7FFF (step 9)
// 78..126 reserved

// WRF entries (working register file)
`define W_F0          4'd0     // frame / product limbs, low ...
`define W_F1          4'd1
`define W_F2          4'd2
`define W_F3          4'd3
`define W_A0          4'd4     // operand A significand word / low limb
`define W_A1          4'd5     // operand A exponent word / high limb
`define W_B0          4'd6
`define W_B1          4'd7
`define W_C0          4'd8
`define W_C1          4'd9
`define W_T0          4'd10    // temporaries
`define W_T1          4'd11
`define W_T2          4'd12
`define W_T3          4'd13
`define W_T4          4'd15
`define W_ZERO        4'd14    // constant zero (never written)

// I/O registers (destination addresses 16..31)
`define IO_OFA        5'd16    // operand file read address [6:0]
`define IO_OFW        5'd17    // operand file write address [6:0]
`define IO_OFD_HI     5'd18    // operand file write data: significand high limb
`define IO_OFD_LO     5'd19    // ... low limb
`define IO_OFD_ES     5'd20    // ... {bit 32: sign, [31:0]: exponent}
`define IO_IUR_LO     5'd21    // iterative unit R (dividend / remainder), low word
`define IO_IUR_HI     5'd22    // ... high word
`define IO_IUD_LO     5'd23    // iterative unit D (divisor / radicand), low word
`define IO_IUD_HI     5'd24    // ... high word
`define IO_SHREG      5'd25    // shift-amount register [11:0], signed; out-of-range writes saturate
`define IO_LOOP       5'd26    // loop counter [7:0]

`endif // FPU_DEF_V
