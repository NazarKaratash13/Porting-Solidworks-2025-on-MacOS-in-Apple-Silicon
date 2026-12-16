"""Bounded PE inventory. This module reads files and never loads them as executable code."""
from contextlib import contextmanager
import hashlib
from pathlib import Path
import re
import struct
import warnings

MACHINES = {0x14c: "x86", 0x8664: "x64", 0xaa64: "arm64", 0xa641: "arm64ec", 0xa64e: "arm64x"}
SUFFIXES = {".exe", ".dll", ".ocx", ".cpl", ".drv", ".arx", ".sldaddin", ".pyd", ".ax", ".sys", ".scr"}
RESOLVERS = {"GetProcAddress", "LdrGetProcedureAddress", "LdrGetProcedureAddressForCaller", "wglGetProcAddress"}
COM_ENTRY = {"CoCreateInstance", "CoCreateInstanceEx", "CoGetClassObject", "CoGetInterfaceAndReleaseStream",
             "CLSIDFromString", "IIDFromString", "GetActiveObject", "LoadTypeLib", "LoadTypeLibEx", "CoInitializeEx"}
FILE_LIMIT = 512 * 1024**2
RELEVANT_NAMES = re.compile(rb"(?<![A-Za-z0-9_])(?:[A-Za-z0-9_-]{2,100}\.(?:dll|ocx)|"
                            rb"(?:NtUser|NtGdi|Dwm|wgl|gluNurbs|CreateWindow|GetDpiFor|SetWindow)[A-Za-z0-9_]{2,75})\x00")
GUID = re.compile(rb"\{[0-9A-Fa-f]{8}-(?:[0-9A-Fa-f]{4}-){3}[0-9A-Fa-f]{12}\}")


def digest(path):
    with open(path, "rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def dll(name):
    name = name.replace("\\", "/").rsplit("/", 1)[-1].lower()
    return name if "." in name else name + ".dll"


def as_text(blob):
    return blob.decode("ascii", "replace") if isinstance(blob, bytes) else str(blob)


def paths(root, extensions=SUFFIXES, recursive=True):
    root = Path(root)
    if root.is_file():
        yield root
        return
    for path in sorted(root.rglob("*") if recursive else root.iterdir()):
        if path.suffix.casefold() in extensions and path.is_file() and not path.is_symlink():
            yield path


@contextmanager
def open_pe(path, keys=(), max_size=FILE_LIMIT):
    import pefile
    if path.stat().st_size > max_size:
        raise ValueError(f"exceeds {max_size} byte PE inspection limit")
    obj = pefile.PE(str(path), fast_load=True)
    try:
        for index in keys:
            obj.parse_data_directories(directories=[index])
        yield obj
    finally:
        obj.close()


def api_sets(obj):
    """Read the actual v6 API set schema, preserving per-importer aliases."""
    section = next((s for s in obj.sections if s.Name.rstrip(b"\0") == b".apiset"), None)
    if section is None:
        return []
    raw = section.get_data()
    version, size, _, count, offset, _, _ = struct.unpack_from("<7I", raw)
    if version != 6 or size > len(raw) or offset + 24 * count > size:
        raise ValueError(f"unsupported or invalid API set v{version}")
    def text(at, size_at):
        if at + size_at > size or size_at % 2:
            raise ValueError("invalid API set string range")
        return raw[at:at+size_at].decode("utf-16-le")
    rows = []
    for i in range(count):
        _, at, chars, _, values, total = struct.unpack_from("<6I", raw, offset + 24*i)
        contract = dll(text(at, chars))
        if values + 20*total > size:
            raise ValueError("invalid API set value range")
        for j in range(total):
            _, alias, alias_len, host, host_len = struct.unpack_from("<5I", raw, values + 20*j)
            rows.append((contract, dll(text(alias, alias_len)) if alias_len else "",
                         dll(text(host, host_len)) if host_len else ""))
    return rows


def managed_imports(path):
    import dnfile
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        obj = dnfile.dnPE(str(path), fast_load=True)
        try:
            obj.parse_data_directories(directories=[14])
            tables = obj.net.mdtables if obj.net else None
            if tables is None:
                raise ValueError("CLR metadata tables unavailable")
            imports = []
            for row in getattr(getattr(tables, "ImplMap", None), "rows", []):
                scope = row.ImportScope.row
                member = row.MemberForwarded.row
                if scope and row.ImportName:
                    metadata = {"managed_member": str(member.Name) if member else None,
                                "implmap_flags": str(row.MappingFlags)}
                    imports.append((dll(str(scope.Name)), str(row.ImportName), "pinvoke", None,
                                    getattr(member, "Rva", None) or None, metadata))
            return imports
        finally:
            obj.close()


def is_legacy_ne(path):
    """Recognize the 16-bit New Executable format without treating malformed PE as NE."""
    with path.open("rb") as stream:
        header = stream.read(64)
        if len(header) != 64 or header[:2] != b"MZ":
            return False
        offset = int.from_bytes(header[60:64], "little")
        if offset < 64 or offset > path.stat().st_size - 64:
            return False
        stream.seek(offset)
        return stream.read(2) == b"NE"


def inspect(path, include_imports=True, hints=False):
    sections = [0, 1, 2, 13, 14] if include_imports else [0]
    with open_pe(path, sections) as obj:
        machine = MACHINES.get(obj.FILE_HEADER.Machine, f"{obj.FILE_HEADER.Machine:#x}")
        managed = len(obj.OPTIONAL_HEADER.DATA_DIRECTORY) > 14 and bool(obj.OPTIONAL_HEADER.DATA_DIRECTORY[14].VirtualAddress)
        builtin = bytes(obj.__data__[0x40:0x60]).startswith(b"Wine builtin DLL")
        exports = []
        for exp in getattr(getattr(obj, "DIRECTORY_ENTRY_EXPORT", None), "symbols", []):
            exports.append((as_text(exp.name) if exp.name else None, exp.ordinal, exp.address,
                            as_text(exp.forwarder) if exp.forwarder else None))
        imports, candidates = [], set()
        names = {path.name.casefold()}
        for key, kind in (("DIRECTORY_ENTRY_IMPORT", "import"), ("DIRECTORY_ENTRY_DELAY_IMPORT", "delay")):
            for desc in getattr(obj, key, []):
                library = dll(as_text(desc.dll))
                for imp in desc.imports:
                    name = as_text(imp.name) if imp.name is not None else f"#{imp.ordinal}"
                    iat = imp.address - obj.OPTIONAL_HEADER.ImageBase
                    imports.append((library, name, kind, iat if iat >= 0 else None, None, {}))
                    names.add(name.casefold())
                    if name in RESOLVERS:
                        candidates.add(("resolver-import", f"{library}!{name}", iat))
                    if name in COM_ENTRY:
                        candidates.add(("com-import", f"{library}!{name}", iat))
        for symbol, _, rva, _ in exports:
            if symbol in {"DllGetClassObject", "DllRegisterServer", "DllCanUnloadNow"}:
                candidates.add(("com-export", symbol, rva))
        resource = getattr(obj, "DIRECTORY_ENTRY_RESOURCE", None)
        for entry in getattr(resource, "entries", ()):
            if entry.name and str(entry.name).casefold() == "typelib":
                candidates.add(("typelib-resource", "TYPELIB", None))
        if hints and any(item[0] in {"resolver-import", "com-import"} for item in candidates):
            for section in obj.sections:
                if section.Name.rstrip(b"\0") not in {b".rdata", b".data", b".rodata"}:
                    continue
                raw = section.get_data(length=min(section.SizeOfRawData, 16*1024**2))
                for match in RELEVANT_NAMES.finditer(raw):
                    name = as_text(match[0][:-1])
                    if name.casefold() not in names:
                        candidates.add(("unbound-string", name, section.VirtualAddress + match.start()))
                    if len(candidates) >= 500:
                        break
                for match in GUID.finditer(raw):
                    candidates.add(("untyped-guid", as_text(match[0]), section.VirtualAddress + match.start()))
                    if len(candidates) >= 500:
                        break
        schema = api_sets(obj) if path.name.casefold() == "apisetschema.dll" else []
        # pefile can warn about a damaged import directory instead of raising.
        parse_warnings = [w for w in obj.get_warnings()
                          if any(key in w.casefold() for key in ("import", "directory", "export"))]
    if include_imports and managed:
        try:
            imports.extend(managed_imports(path))
        except (ValueError, AttributeError, IndexError, struct.error) as error:
            parse_warnings.append(f"CLR metadata: {error}")
    return {"machine": machine, "builtin": builtin, "managed": managed, "exports": exports, "imports": imports,
            "apisets": schema, "hints": sorted(candidates), "warnings": parse_warnings}


def x64_sites(path, iats, byte_limit=64*1024**2):
    """Map RIP-relative CALL/JMP operands to selected x64 IAT slots."""
    from capstone import Cs, CS_ARCH_X86, CS_MODE_64
    from capstone.x86_const import X86_INS_CALL, X86_INS_JMP, X86_OP_IMM, X86_OP_MEM, X86_REG_RIP

    dis = Cs(CS_ARCH_X86, CS_MODE_64)
    dis.detail = True
    dis.skipdata = True
    hits, branches, scanned, truncated = [], [], 0, False
    with open_pe(path) as obj:
        if obj.FILE_HEADER.Machine != 0x8664:
            raise ValueError("IAT callsite disassembly currently supports x64 only")
        for section in obj.sections:
            if not section.Characteristics & 0x20000000:
                continue
            length = min(section.SizeOfRawData, byte_limit - scanned)
            if length < section.SizeOfRawData:
                truncated = True
            if length <= 0:
                break
            scanned += length
            raw = section.get_data(length=length)
            offset = 0
            while offset < len(raw):
                boundary = min(len(raw), offset + 64*1024)
                start_rva = section.VirtualAddress + offset
                end_rva = section.VirtualAddress + boundary
                # A lookahead covers an x86 instruction crossing the chunk boundary.
                for insn in dis.disasm(raw[offset:boundary+15], start_rva):
                    if insn.address >= end_rva:
                        break
                    offset = insn.address + insn.size - section.VirtualAddress
                    if insn.id not in {X86_INS_CALL, X86_INS_JMP} or len(insn.operands) != 1:
                        continue
                    op = insn.operands[0]
                    if op.type == X86_OP_IMM:
                        branches.append((op.imm, insn.address, insn.mnemonic))
                    if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP and not op.mem.index:
                        slot = insn.address + insn.size + op.mem.disp
                        if slot in iats:
                            hits.append((slot, insn.address, insn.mnemonic))
                if offset <= start_rva - section.VirtualAddress:
                    break
    thunks = {rva: slot for slot, rva, instruction in hits if instruction == "jmp"}
    hits.extend((thunks[target], rva, instruction + "-via-thunk") for target, rva, instruction in branches
                if target in thunks)
    return sorted(set(hits)), scanned, truncated
