#!/usr/bin/env python3
"""Writes x86-64 assembly with one exported function per instruction form, for replay.c.

Each function makes its inputs from the random state (either raw values: doubles including NaNs, infinities and
denormals, or well-mixed bits), executes one instruction, stores the flags the instruction defines, and returns. The
harness compares every register and all memory. Flags the architecture leaves undefined are not looked at.

    insn_tests.py > insns.s
    clang --target=x86_64-pc-windows-msvc -c insns.s -o insns.obj
    lld-link /dll /noentry /nodefaultlib insns.obj /out:insns.dll
"""
ALL = 'cpazso'
tests = []  # (instruction text, defined flags)


def t(text, flags=''):
    tests.append((text, flags))


R = {8: ('al', 'dl'), 16: ('ax', 'dx'), 32: ('eax', 'edx'), 64: ('rax', 'rdx')}
PTR = {8: 'byte', 16: 'word', 32: 'dword', 64: 'qword', 128: 'xmmword'}


def m(bits):
    return f'{PTR[bits]} ptr [r8]'


for b, (a, d) in R.items():
    for op, fl in (('add', ALL), ('sub', ALL), ('adc', ALL), ('sbb', ALL), ('cmp', ALL), ('and', 'cpzso'),
                   ('or', 'cpzso'), ('xor', 'cpzso'), ('test', 'cpzso')):
        t(f'{op} {a}, {d}', fl)
        t(f'{op} {m(b)}, {d}', fl)
        t(f'{op} {a}, -7', fl)
        if op != 'test':
            t(f'{op} {a}, {m(b)}', fl)
    for op, fl in (('inc', ALL), ('dec', ALL), ('neg', ALL), ('not', ALL)):
        t(f'{op} {a}', fl)
        t(f'{op} {m(b)}', fl)
    for op in ('shl', 'shr', 'sar', 'rol', 'ror'):
        rot = op[0] == 'r'
        for n in (1, 3, b - 1):
            t(f'{op} {a}, {n}', ('c' if rot else 'cpzs') + ('o' if n == 1 else ''))
        t(f'{op} {a}, cl', 'c' if rot else 'pzs')
        t(f'{op} {m(b)}, cl', '' if rot else 'pzs')
    t(f'xchg {m(b)}, {a}')
    t(f'xchg {a}, {d}')
    t(f'xchg {dict(zip((8, 16, 32, 64), ("bl", "bx", "ebx", "rbx")))[b]}, {d}')
    t(f'lock add {m(b)}, {d}', ALL)
    t(f'lock and {m(b)}, {d}', 'cpzso')
    t(f'lock inc {m(b)}', ALL)
    if b >= 32:
        t(f'lock xadd {m(b)}, {d}', ALL)
        t(f'lock cmpxchg {m(b)}, {d}', ALL)
        t(f'mov {a}, {m(b)}\n  lock cmpxchg {m(b)}, {d}', ALL)
        t(f'bswap {a}')
        t(f'mul {d}', 'co')
        t(f'imul {d}', 'co')
        for op in ('shld', 'shrd'):
            for n in (1, 5, b - 1):
                t(f'{op} {a}, {d}, {n}', 'cpzs' + ('o' if n == 1 else ''))
            t(f'{op} {a}, {d}, cl', 'cpzs')
            t(f'{op} {m(b)}, {d}, 9', 'cpzs')
        ext = {32: 'cdq', 64: 'cqo'}[b]
        t(f'{ext}\n  or {"ebx" if b == 32 else "rbx"}, 1\n  '
          f'idiv {"ebx" if b == 32 else "rbx"}')
        t(f'xor edx, edx\n  or {"ebx" if b == 32 else "rbx"}, 1\n  div {"ebx" if b == 32 else "rbx"}')
    if b >= 16:
        t(f'imul {a}, {d}', 'co')
        t(f'imul {a}, {m(b)}', 'co')
        t(f'imul {a}, {d}, -77', 'co')
        for op in ('bt', 'bts', 'btr', 'btc'):
            t(f'{op} {a}, {d}', 'c')
            t(f'{op} {a}, {b - 3}', 'c')
            t(f'{op} {m(b)}, 5', 'c')
        for op, fl in (('bsf', 'z'), ('bsr', 'z'), ('tzcnt', 'cz'), ('lzcnt', 'cz'), ('popcnt', ALL)):
            t(f'{op} {a}, {d}', fl)
            t(f'{op} {a}, {m(b)}', fl)
        t(f'xor edx, edx\n  bsf {a}, {d}', 'z')
        for cc in ('o', 'b', 'e', 'be', 's', 'p', 'l', 'le', 'no', 'ae', 'ne', 'a', 'ns', 'np', 'ge', 'g'):
            t(f'cmp ebx, r11d\n  cmov{cc} {a}, {d}')
        t(f'movsx {a}, dl')
        t(f'movzx {a}, {m(8)}')
for s in ('movsx eax, dx', 'movzx eax, word ptr [r8]', 'movsxd rax, edx', 'cbw', 'cwde', 'cdqe', 'cwd', 'cdq', 'cqo',
          'mov ah, dl', 'add ah, dh', 'movzx eax, dh', 'lea eax, [rdx + rbx*4 + 9]', 'lea rax, [rdx + rbx*8 - 5]'):
    t(s)
for s in ('stc', 'clc', 'cmc'):
    t(s, 'c')
for s in ('stosb', 'stosw', 'stosd', 'stosq', 'movsb', 'movsw', 'movsd', 'movsq'):
    t(f'mov rdi, r8\n  lea rsi, [r9 + 64]\n  and ecx, 15\n  rep {s}')
    t(f'mov rdi, r8\n  lea rsi, [r9 + 64]\n  {s}')

X = 'xmm0, xmm1'
XM = 'xmm0, xmmword ptr [r8]'
for op in ('add', 'sub', 'mul', 'div', 'min', 'max', 'sqrt'):
    for k, b in (('sd', 64), ('ss', 32), ('pd', 128), ('ps', 128)):
        t(f'{op}{k} {X}')
        t(f'{op}{k} xmm0, {m(b)}')
        t(f'movaps xmm0, xmm1\n  {op}{k} {X}')
for op in ('and', 'andn', 'or', 'xor'):
    for k in ('pd', 'ps'):
        t(f'{op}{k} {X}')
        t(f'{op}{k} {XM}')
    t(f'p{op} {X}')
for mask in (0x7fffffffffffffff, 0x8000000000000000, 0x7fffffff7fffffff, 0x8000000080000000):  # x86's fabs and fneg
    for op in ('andpd', 'xorpd', 'andnpd', 'orpd'):
        t(f'movabs rax, {mask}\n  movq xmm1, rax\n  punpcklqdq xmm1, xmm1\n  {op} {X}')
for op in ('addsubpd', 'addsubps', 'haddpd', 'haddps', 'hsubpd', 'hsubps', 'unpcklpd', 'unpckhpd', 'unpcklps',
           'unpckhps', 'movsldup', 'movshdup', 'cvtps2dq', 'cvttps2dq', 'cvtpd2dq', 'cvttpd2dq', 'cvtdq2ps', 'cvtpd2ps'):
    t(f'{op} {X}')
    t(f'{op} {XM}')
for s in ('cvtdq2pd', 'cvtps2pd', 'cvtsd2ss', 'cvtss2sd', 'movsd', 'movss', 'movhlps', 'movlhps', 'movddup', 'movq'):
    t(f'{s} {X}')
for r in ('eax', 'rax'):
    for s in ('cvtsd2si', 'cvttsd2si', 'cvtss2si', 'cvttss2si'):
        t(f'{s} {r}, xmm1')
        t(f'{s} {r}, {m(64 if "sd2" in s else 32)}')
    for s in ('cvtsi2sd', 'cvtsi2ss'):
        t(f'{s} xmm0, {r}')
    for s in ('movmskpd', 'movmskps', 'pmovmskb'):
        t(f'{s} eax, xmm1')
for s in ('ucomisd', 'comisd', 'ucomiss', 'comiss'):
    t(f'{s} {X}', ALL)
    t(f'{s} xmm0, {m(64 if s.endswith("sd") else 32)}', ALL)
    t(f'{s} xmm1, xmm1', ALL)
t(f'ptest {X}', ALL)
t(f'ptest {XM}', ALL)
for k, b in (('sd', 64), ('ss', 32), ('pd', 128), ('ps', 128)):
    for i in range(8):
        t(f'cmp{k} {X}, {i}')
    t(f'cmp{k} xmm0, {m(b)}, 1')
    for i in range(5):
        t(f'round{k} {X}, {i}')
    t(f'round{k} xmm0, {m(b)}, 1')
P2 = '''paddb paddw paddd paddq psubb psubw psubd psubq paddsb paddsw paddusb paddusw psubsb psubsw psubusb psubusw pmullw
pmulld pmulhw pmulhuw pmaddwd pmuludq pmuldq pcmpeqb pcmpeqw pcmpeqd pcmpeqq pcmpgtb pcmpgtw pcmpgtd pcmpgtq pminsb
pminsw pminsd pmaxsb pmaxsw pmaxsd pminub pminuw pminud pmaxub pmaxuw pmaxud pavgb pavgw psadbw punpcklbw punpckhbw
punpcklwd punpckhwd punpckldq punpckhdq punpcklqdq punpckhqdq packsswb packssdw packuswb packusdw pshufb pabsb pabsw
pabsd'''.split()
for op in P2:
    t(f'{op} {X}')
    t(f'{op} {XM}')
for op, w in (('w', 16), ('d', 32), ('q', 64)):
    for s in ('psll', 'psrl') + (('psra',) if w < 64 else ()):
        for n in (1, w - 1, w, 200):
            t(f'{s}{op} xmm0, {n}')
        t(f'{s}{op} {X}')
        t(f'mov eax, {w // 3}\n  movd xmm1, eax\n  {s}{op} {X}')
for s in ('pslldq', 'psrldq'):
    for n in (0, 5, 15, 16):
        t(f'{s} xmm0, {n}')
for n in (0, 0x1b, 0x4e, 0xd8, 0xff, 0x72):
    for s in ('pshufd', 'pshuflw', 'pshufhw', 'shufps', 'shufpd', 'blendps', 'blendpd', 'pblendw', 'insertps'):
        t(f'{s} {X}, {n}')
for n in (0, 1, 7, 16, 21, 32):
    t(f'palignr {X}, {n}')
for s, r, n in (('b', 'eax', 11), ('w', 'eax', 5), ('d', 'eax', 3), ('q', 'rax', 1)):
    t(f'pinsr{s} xmm0, {r}, {n}')
    t(f'pextr{s} {r}, xmm1, {n}')
    t(f'pextr{s} {m({"b": 8, "w": 16, "d": 32, "q": 64}[s])}, xmm1, {n}')
t('extractps eax, xmm1, 2')
for s in ('pblendvb', 'blendvps', 'blendvpd'):
    t(f'{s} xmm2, xmm1, xmm0')
for a, b, n in (('b', 'w', 64), ('b', 'd', 32), ('b', 'q', 16), ('w', 'd', 64), ('w', 'q', 32), ('d', 'q', 64)):
    for s in 'sz':
        t(f'pmov{s}x{a}{b} {X}')
        t(f'pmov{s}x{a}{b} xmm0, {m(n)}')
for s in ('movntps', 'movntpd', 'movntdq', 'movups', 'movapd', 'movdqa'):
    t(f'{s} xmmword ptr [r8], xmm1')
for s in ('movhpd', 'movlpd'):
    t(f'{s} xmm0, qword ptr [r8]')
    t(f'{s} qword ptr [r8], xmm1')
t('movnti qword ptr [r8], rax')
t('lddqu xmm0, xmmword ptr [r8 + 3]')
t('movups xmm0, xmmword ptr [r8 + 5]')
for n in (1, 2, 3, 5, 7):  # accesses that are not aligned, for the ordered (acquire/release) paths
    t(f'mov rax, qword ptr [r8 + {n}]')
    t(f'mov dword ptr [r8 + {n}], edx')
    t(f'add word ptr [r8 + {n}], dx', ALL)

SETCC = {'c': 'setb', 'p': 'setp', 'z': 'sete', 's': 'sets', 'o': 'seto', 'a': None}
MIX = '''  movabs r11, 0x9E3779B97F4A7C15
  mov rax, [r9]
  imul rax, r11
  mov rdx, [r9 + 8]
  imul rdx, r11
  mov rbx, [r9 + 16]
  imul rbx, r11
  mov rcx, [r9 + 24]
  imul rcx, r11
  shr rcx, 40
'''
MIXX = '''  mov r10, [r9 + 32]
  imul r10, r11
  movq xmm0, r10
  bswap r10
  imul r10, r11
  movq xmm1, r10
  punpcklqdq xmm0, xmm1
  imul r10, r11
  bswap r10
  pinsrq xmm1, r10, 1
'''
print('  .intel_syntax noprefix\n  .text')
names = []
for i, (text, flags) in enumerate(tests):
    for mixed in (0, 1):
        name = f't{i}_{mixed}'
        names.append(name)
        print(f'  .p2align 4\n  .globl {name}\n{name}:  # {text.splitlines()[-1].strip()}')
        print('  mov [rsp + 8], rbx\n  mov [rsp + 16], rsi\n  mov [rsp + 24], rdi')
        print(MIX + (MIXX if mixed else ''), end='')
        print('  cmp rbx, rdx')  # defined flags on entry
        print('  ' + text)
        for j, f in enumerate(flags):
            if SETCC[f]:
                print(f'  {SETCC[f]} byte ptr [r9 + {200 + j}]')
        print('  mov [r9 + 192], rbx\n  mov rbx, [rsp + 8]\n  mov rsi, [rsp + 16]\n  mov rdi, [rsp + 24]\n  ret')
print('  .section .drectve,"yn"')
for n in names:
    print(f'  .ascii " /export:{n}"')
