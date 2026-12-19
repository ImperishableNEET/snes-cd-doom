"""Fill MIPS I branch slots using only local, nontrapping register operations."""

import re


# Clang uses both names and numbers, including within one function.
_REGISTER_NAMES = (
    "zero", "at", "v0", "v1", "a0", "a1", "a2", "a3",
    "t0", "t1", "t2", "t3", "t4", "t5", "t6", "t7",
    "s0", "s1", "s2", "s3", "s4", "s5", "s6", "s7",
    "t8", "t9", "k0", "k1", "gp", "sp", "fp", "ra",
)
_REGISTERS = {name: i for i, name in enumerate(_REGISTER_NAMES)}
_REGISTERS.update({str(i): i for i in range(32)})
_REGISTERS["s8"] = 30
_REGISTER = re.compile(r"\$([a-z0-9]+)")
_ALU = {"addu", "addiu", "subu", "and", "andi", "or", "ori", "xor", "xori",
        "nor", "slt", "slti", "sltu", "sltiu", "sll", "srl", "sra", "sllv",
        "srlv", "srav", "lui", "move", "negu", "not"}
_BRANCH = {"b", "j", "jal", "jr", "jalr", "beq", "bne", "beqz", "bnez",
           "bgez", "bgtz", "blez", "bltz"}
_TRANSFER = _BRANCH | {"bal", "bgezal", "bltzal"}
_DELAYED_LOAD = {"lb", "lbu", "lh", "lhu", "lw", "lwl", "lwr", "mfc0", "mfc2", "cfc2"}
_STACK_STORE = re.compile(r"^\$([a-z0-9]+),\s*(-?\d+)\(\$(?:sp|29)\)$")


def _instruction(line):
    return line.partition("#")[0].split()


def _registers(fields):
    operands = " ".join(fields).split(",")
    result = []
    for operand in operands:
        symbol = _REGISTER.fullmatch(operand.strip())
        if symbol:
            result.append(_REGISTERS[symbol[1]])
    return result


def _register_operation(fields):
    registers = _registers(fields[1:])
    if fields[0] in _ALU and registers:
        return {registers[0]}, set(registers[1:])
    # An aligned ABI spill into the current stack frame can fill an adjacent
    # slot. Leave general memory writes in place, including all MMIO.
    if fields[0] == "sw":
        spill = _STACK_STORE.fullmatch(" ".join(fields[1:]))
        if spill and int(spill[2]) >= 0 and int(spill[2]) % 4 == 0:
            return set(), {29, _REGISTERS[spill[1]]}
    return None


def _branch_operation(fields):
    opcode = fields[0]
    registers = _registers(fields[1:])
    if opcode == "jal" or (opcode == "jalr" and len(registers) == 1):
        return {31}, set(registers)
    if opcode == "jalr":
        return {registers[0]}, set(registers[1:])
    return set(), set(registers)


def _compatible(writes, reads, later_writes, later_reads):
    return not (writes & (later_writes | later_reads) or reads & later_writes)


def _memory_operation(fields):
    """Track bases and data registers. Never reorder memory transactions."""
    op = fields[0]
    if op not in {"lb", "lbu", "lh", "lhu", "lw", "sb", "sh", "sw"}:
        return None
    operands = " ".join(fields[1:])
    match = re.fullmatch(r"\$([a-z0-9]+),\s*[^$]*\(\$([a-z0-9]+)\)", operands)
    if not match:
        return None
    data, base = _REGISTERS[match[1]], _REGISTERS[match[2]]
    return ({data}, {base}) if op[0] == "l" else (set(), {base, data})


def _candidate(preceding, branch):
    memory = _memory_operation(branch)
    later_writes, later_reads = memory or _branch_operation(branch)
    crossed_memory = bool(memory)
    for pos in range(len(preceding) - 1, 0, -1):
        index, operation = preceding[pos]
        prior = preceding[pos - 1][1]
        if prior[0] in _TRANSFER:
            break
        access = _register_operation(operation)
        if not access or (crossed_memory and operation[0] not in _ALU):
            effect = _memory_operation(operation)
            if not effect:
                break
            later_writes |= effect[0]
            later_reads |= effect[1]
            crossed_memory = True
            continue
        writes, reads = access
        delayed_write = set()
        if prior[0] in _DELAYED_LOAD:
            delayed_write.update(_registers(prior[1:])[:1])
        if (_compatible(writes, reads, later_writes, later_reads)
                and not delayed_write & (writes | reads | later_writes | later_reads)):
            return index
        if operation[0] not in _ALU:
            crossed_memory = True
        later_writes |= writes
        later_reads |= reads
    return None


def schedule_branch_slots(source):
    """Schedule straight-line compiler output. Leave inline assembly intact."""
    lines = source.splitlines(keepends=True)
    preceding = []
    inline = False
    scheduled = 0
    for index, line in enumerate(lines):
        token = line.strip()
        if token == "#APP":
            inline = True
        elif token == "#NO_APP":
            inline = False
        fields = _instruction(line)
        if inline or token in ("#APP", "#NO_APP"):
            preceding.clear()
            continue
        if not fields:
            continue
        opcode = fields[0]
        if opcode[0] == "." or opcode.endswith(":"):
            # The boundary matters even when it doesn't emit an instruction.
            preceding.clear()
            continue
        if ((opcode in _BRANCH or (opcode in _DELAYED_LOAD and _memory_operation(fields)))
                and index + 1 < len(lines)
                and _instruction(lines[index + 1]) == ["nop"]):
            earlier_index = _candidate(preceding, fields)
            if earlier_index is not None:
                lines[index + 1] = lines[earlier_index]
                lines[earlier_index] = ""
                scheduled += 1
                preceding.clear()
        # Retain the control transfer long enough to identify its slot.
        if opcode in _TRANSFER:
            preceding.clear()
        preceding = (preceding + [(index, fields)])[-8:]
    return "".join(lines), scheduled
