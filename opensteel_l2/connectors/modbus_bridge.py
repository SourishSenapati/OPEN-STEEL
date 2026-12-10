"""
Zero-Dependency Industrial Modbus TCP Read-Only Client (RFC / Modbus Application Protocol v1.1b3).
Supports Function Code 0x03 (Read Holding Registers) and 0x04 (Read Input Registers)
with IEEE-754 float32 (ABCD big-endian / CDAB word-swapped) and int16/uint16 decoding.

Strictly READ-ONLY by design: write function codes (0x05, 0x06, 0x0F, 0x10) are intentionally
not implemented so Level 2 advisory software can never alter Level 1 PLC safety state.
"""

import socket
import struct
from dataclasses import dataclass
from typing import Dict, List, Any, Optional


@dataclass
class ModbusTagSpec:
    tag_name: str
    address: int            # 0-based Modbus register offset
    func_code: int = 3      # 3 = Holding Registers, 4 = Input Registers
    data_type: str = "float32_be"  # float32_be | float32_swap | uint16 | int16
    scale: float = 1.0
    offset: float = 0.0
    unit: str = ""


class ReadOnlyModbusTCPClient:
    """Minimal, auditable Modbus TCP client using Python standard-library sockets."""

    def __init__(self, host: str = "127.0.0.1", port: int = 502, unit_id: int = 1, timeout_s: float = 3.0):
        self.host = host
        self.port = port
        self.unit_id = unit_id
        self.timeout_s = timeout_s
        self._tx_id = 0

    def _next_tx_id(self) -> int:
        self._tx_id = (self._tx_id + 1) & 0xFFFF
        return self._tx_id

    def read_registers(self, address: int, count: int, func_code: int = 3) -> List[int]:
        if func_code not in (3, 4):
            raise ValueError(f"Only read-only function codes 3 and 4 are permitted (got {func_code}).")
        if not (1 <= count <= 125):
            raise ValueError("Modbus register count must be between 1 and 125.")

        tx_id = self._next_tx_id()
        # MBAP Header (7 bytes): TxID(2), ProtocolID(2)=0, Length(2)=6, UnitID(1)
        # PDU (5 bytes): FuncCode(1), StartAddr(2), Quantity(2)
        request = struct.pack(">HHHBBHH", tx_id, 0, 6, self.unit_id, func_code, address, count)

        with socket.create_connection((self.host, self.port), timeout=self.timeout_s) as sock:
            sock.sendall(request)
            header = self._recv_exact(sock, 7)
            r_tx, r_proto, r_len, r_unit = struct.unpack(">HHHB", header)
            if r_tx != tx_id or r_proto != 0:
                raise IOError("Modbus TCP header mismatch.")
            pdu = self._recv_exact(sock, r_len - 1)

        r_fc = pdu[0]
        if r_fc & 0x80:
            exc_code = pdu[1] if len(pdu) > 1 else -1
            raise IOError(f"Modbus exception code 0x{exc_code:02X} for FC 0x{func_code:02X} @ {address}")
        byte_count = pdu[1]
        reg_bytes = pdu[2:2 + byte_count]
        return list(struct.unpack(f">{byte_count // 2}H", reg_bytes))

    @staticmethod
    def _recv_exact(sock: socket.socket, n: int) -> bytes:
        buf = bytearray()
        while len(buf) < n:
            chunk = sock.recv(n - len(buf))
            if not chunk:
                raise EOFError("Connection closed prematurely by Modbus server.")
            buf.extend(chunk)
        return bytes(buf)

    @staticmethod
    def decode_value(regs: List[int], data_type: str, scale: float = 1.0, offset: float = 0.0) -> float:
        if data_type == "uint16":
            raw = float(regs[0])
        elif data_type == "int16":
            raw = float(struct.unpack(">h", struct.pack(">H", regs[0]))[0])
        elif data_type == "float32_be":
            raw = float(struct.unpack(">f", struct.pack(">HH", regs[0], regs[1]))[0])
        elif data_type == "float32_swap":
            raw = float(struct.unpack(">f", struct.pack(">HH", regs[1], regs[0]))[0])
        else:
            raise ValueError(f"Unsupported Modbus data_type: {data_type}")
        return raw * scale + offset

    def poll_tag_map(self, tags: List[ModbusTagSpec]) -> Dict[str, Any]:
        """Reads all configured plant tags and returns engineering-unit values."""
        snapshot: Dict[str, Any] = {}
        for t in tags:
            n_regs = 2 if t.data_type.startswith("float32") else 1
            regs = self.read_registers(t.address, n_regs, t.func_code)
            snapshot[t.tag_name] = round(self.decode_value(regs, t.data_type, t.scale, t.offset), 4)
        return snapshot


class LocalModbusMockPLC:
    """
    Lightweight loopback Modbus TCP responder for automated FAT / CI testing without physical PLC hardware.
    """

    def __init__(self, register_map: Dict[int, int]):
        self.registers = dict(register_map)
        self._sock: Optional[socket.socket] = None
        self.port: int = 0
        self._running = False

    @staticmethod
    def encode_float32_be(val: float) -> List[int]:
        hi, lo = struct.unpack(">HH", struct.pack(">f", val))
        return [hi, lo]

    def start_background(self):
        import threading
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self.port = self._sock.getsockname()[1]
        self._sock.listen(5)
        self._sock.settimeout(0.5)
        self._running = True
        self._thread = threading.Thread(target=self._serve_loop, daemon=True)
        self._thread.start()
        return self.port

    def _serve_loop(self):
        while self._running:
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                req = conn.recv(256)
                if len(req) >= 12:
                    tx_id, proto, _, unit_id, fc, addr, qty = struct.unpack(">HHHBBHH", req[:12])
                    if fc in (3, 4):
                        vals = [self.registers.get(addr + i, 0) for i in range(qty)]
                        payload = struct.pack(f">BB{qty}H", fc, qty * 2, *vals)
                        mbap = struct.pack(">HHHB", tx_id, proto, len(payload) + 1, unit_id)
                        conn.sendall(mbap + payload)

    def stop(self):
        self._running = False
        if self._sock:
            try:
                self._sock.close()
            except OSError:
                pass
