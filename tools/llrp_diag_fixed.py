"""Small LLRP diagnostic for the Impinj R420 + WISP6 camera firmware.

Usage:
  python llrp_diag.py HOST caps                      # print the reader's RF mode table
  python llrp_diag.py HOST power                     # current transmit power per antenna (read-only)
  python llrp_diag.py HOST specs [--delete ID]       # list ROSpecs / AccessSpecs, optionally delete one ROSpec
  python llrp_diag.py HOST inv [--mode N] [--select] [--seconds S] [--antenna A]
  python llrp_diag.py HOST read EPC [--mode N] [--select] [--words W] [--write VALUE]

The encodings mirror camera-reader/Llrp.cs so results are comparable.
"""
import argparse, socket, struct, time

ROSPEC_ID = 0x0D1A0001  # distinct from camera-reader's 0xCA010001
ACCESS_ID = 0x0D1A0002


# MSP430FR5969 SYSRSTIV values (what reset the MCU)
RESET_CAUSES = {0x00: 'none recorded', 0x02: 'BOR: power-up / supply fell below the brownout level',
                0x04: 'RST pin', 0x06: 'software BOR (our fallback reset)', 0x0E: 'SVSH: supply (VREG) dipped too low',
                0x14: 'software POR', 0x16: 'watchdog timeout', 0x18: 'watchdog password violation',
                0x1A: 'FRAM password violation', 0x1C: 'FRAM uncorrectable bit error', 0x1E: 'peripheral/config fetch',
                0x20: 'PMM password violation', 0x22: 'MPU password violation', 0x24: 'CS password violation',
                0x26: 'MPU violation (MPUSEGPIFG)', 0x28: 'MPU violation (MPUSEGIIFG)', 0x2A: 'MPU segment 1 violation',
                0x2C: 'MPU segment 2 violation', 0x2E: 'MPU segment 3 violation', 0x30: 'FRAM access time error'}

def word(v): return struct.pack('>H', v)
def dword(v): return struct.pack('>I', v)
def param(t, *parts):
    body = b''.join(parts)
    return word(t) + word(len(body) + 4) + body


def params(data):
    i = 0
    while i < len(data):
        if data[i] & 0x80:
            t = data[i] & 0x7F
            size = {1: 2, 7: 2, 8: 2, 10: 2, 11: 2, 12: 2, 14: 2, 15: 2, 17: 2, 19: 2, 20: 2,
                    2: 8, 3: 8, 4: 8, 5: 8, 6: 1, 9: 4, 16: 4, 18: 4, 13: 12}[t]
            yield t, data[i + 1:i + 1 + size]
            i += 1 + size
        else:
            t, n = struct.unpack('>HH', data[i:i + 4])
            yield t & 0x3FF, data[i + 4:i + n]
            i += n


class Reader:
    def __init__(self, host):
        self.s = socket.create_connection((host, 5084), timeout=5)
        self.mid = 0
        t, _, body = self.recv()
        assert t == 63, t

    def recv(self, timeout=5):
        self.s.settimeout(timeout)
        h = b''
        while len(h) < 10:
            chunk = self.s.recv(10 - len(h))
            if not chunk: raise ConnectionError('reader closed connection')
            h += chunk
        vt, n, mid = struct.unpack('>HII', h)
        body = b''
        while len(body) < n - 10:
            body += self.s.recv(n - 10 - len(body))
        return vt & 0x3FF, mid, body

    def send(self, t, body=b''):
        self.mid += 1
        self.s.sendall(struct.pack('>HII', (1 << 10) | t, 10 + len(body), self.mid) + body)
        return self.mid

    def request(self, t, body=b'', check=True):
        mid = self.send(t, body)
        while True:
            rt, rmid, rbody = self.recv()
            if rmid == mid and rt not in (61, 62, 63):
                for pt, pb in params(rbody):
                    if pt == 287:
                        code, n = struct.unpack('>HH', pb[:4])
                        if code and check:
                            raise RuntimeError(f'LLRP {t} failed ({code}): {pb[4:4 + n].decode(errors="replace")}')
                        return rbody, code
                return rbody, 0
            if rt == 62:
                self.send(72)

    def close(self):
        try:
            self.send(14)
        finally:
            self.s.close()


def inventory_spec(antenna, mode, select):
    cmd_parts = []
    if select:
        mask = param(332, b'\x40', word(32), word(16), b'\xCA\x01')
        cmd_parts.append(param(331, b'\x40', mask, param(334, b'\x00')))
    if mode is not None:
        cmd_parts.append(param(335, word(mode), word(0)))
    cmd_parts.append(param(336, b'\x00', word(1), dword(0)))
    command = param(330, b'\x00', *cmd_parts)
    inv = param(186, word(1), b'\x01', param(222, word(antenna), command))
    ai = param(183, word(1), word(antenna), param(184, b'\x00', dword(0)), inv)
    boundary = param(178, param(179, b'\x00'), param(182, b'\x00', dword(0)))
    # Report every tag: antenna, peak RSSI, seen count, access spec id.
    report = param(237, b'\x01', word(1), param(238, word(0x1000 | 0x0400 | 0x0080 | 0x0040)))
    return param(177, dword(ROSPEC_ID), b'\x00\x00', boundary, ai, report)


def access_spec(antenna, epc, words, write, bank=3, ptr=0, readback=False):
    target = param(339, b'\x60', word(32), word(96), b'\xFF' * 12, word(96), bytes.fromhex(epc))
    read_op = param(341, word(2 if write is not None else 1), dword(0), bytes([bank << 6]), word(ptr), word(words))
    if write is None:
        op = read_op
    else:
        # The firmware ignores a repeated capture command with the same token, so
        # write-then-read on every access triggers one capture and then polls it.
        op = param(342, word(1), dword(0), b'\xC0', word(0), word(1), word(write))
        if readback:
            op += read_op
    return param(207, dword(ACCESS_ID), word(antenna), b'\x01\x00', dword(ROSPEC_ID),
                 param(208, b'\x00', word(0)),  # null stop trigger: keep doing it
                 param(209, param(338, target), op), param(239, b'\x01'))


def tag_reports(body):
    for t, b in params(body):
        if t != 240:
            continue
        info = {}
        for pt, pb in params(b):
            if pt == 13: info['epc'] = pb.hex().upper()
            elif pt == 241: info['epc'] = pb[2:].hex().upper()
            elif pt == 1: info['ant'] = struct.unpack('>H', pb)[0]
            elif pt == 6: info['rssi'] = struct.unpack('b', pb)[0]
            elif pt == 8: info['seen'] = struct.unpack('>H', pb)[0]
            elif pt == 16: info['access'] = struct.unpack('>I', pb)[0]
            elif pt in (349, 350):
                result = pb[0]
                info.setdefault('ops', []).append(
                    ('read' if pt == 349 else 'write', result, pb[5:].hex().upper() if pt == 349 else ''))
        yield info


def cleanup(r):
    """Remove all configured ROSpecs/AccessSpecs before this standalone diagnostic.

    The R420 permits only one ROSpec. A previous camera-reader session may have
    left ROSpec 0xCA010001 configured, while this script uses 0x0D1A0001.
    This diagnostic takes exclusive control of the reader while it runs.
    """
    # Enumerate, disable, and delete every ROSpec (LLRP parameter type 177).
    try:
        body, _ = r.request(26)  # GET_ROSPECS
        rospec_ids = [
            struct.unpack('>I', b[:4])[0]
            for t, b in params(body) if t == 177 and len(b) >= 4
        ]
        for rid in rospec_ids:
            if rid != ROSPEC_ID:
                print(f'  removing existing ROSpec 0x{rid:08X} to free the R420')
            r.request(23, dword(rid), check=False)  # DISABLE_ROSPEC
            r.request(21, dword(rid), check=False)  # DELETE_ROSPEC
    except Exception as e:
        print(f'  warning: ROSpec enumeration/cleanup failed: {e}')
        r.request(23, dword(ROSPEC_ID), check=False)
        r.request(21, dword(ROSPEC_ID), check=False)

    # Enumerate, disable, and delete all AccessSpecs (parameter type 207).
    try:
        body, _ = r.request(44)  # GET_ACCESSSPECS
        access_ids = [
            struct.unpack('>I', b[:4])[0]
            for t, b in params(body) if t == 207 and len(b) >= 4
        ]
        for aid in access_ids:
            r.request(43, dword(aid), check=False)  # DISABLE_ACCESSSPEC
            r.request(41, dword(aid), check=False)  # DELETE_ACCESSSPEC
    except Exception as e:
        print(f'  warning: AccessSpec enumeration/cleanup failed: {e}')
        r.request(43, dword(ACCESS_ID), check=False)
        r.request(41, dword(ACCESS_ID), check=False)


def run(r, args, access=None, switch=None):
    """switch = (seconds, access2): after that many seconds, replace the AccessSpec
    with access2 while the ROSpec keeps running (RF stays on, so a battery-free
    tag keeps its RAM state between the two phases)."""
    print('Preparing reader: this standalone diagnostic will remove existing ROSpecs/AccessSpecs.')
    cleanup(r)
    r.request(20, inventory_spec(args.antenna, args.mode, args.select))
    try:
        if access:
            r.request(40, access)
            r.request(42, dword(ACCESS_ID))
        r.request(24, dword(ROSPEC_ID))
        r.request(22, dword(ROSPEC_ID))
        end = time.time() + args.seconds
        seen, ops = {}, {}
        last_window, t0 = None, time.time()
        while time.time() < end:
            if switch and time.time() - t0 >= switch[0]:
                r.request(43, dword(ACCESS_ID), check=False)  # DISABLE_ACCESSSPEC
                r.request(41, dword(ACCESS_ID), check=False)  # DELETE_ACCESSSPEC
                r.request(40, switch[1])
                r.request(42, dword(ACCESS_ID))
                print(f'  [{time.time() - t0:5.1f}s] switched to reading the window (RF kept on)')
                switch = None
                last_window = None
            try:
                t, _, body = r.recv(timeout=max(0.1, end - time.time()))
            except socket.timeout:
                break
            if t == 62:
                r.send(72)
            if t != 61:
                continue
            for info in tag_reports(body):
                e = info.get('epc', '?')
                d = seen.setdefault(e, {'reports': 0, 'count': 0, 'rssi': []})
                d['reports'] += 1
                d['count'] += info.get('seen', 1)
                if 'rssi' in info: d['rssi'].append(info['rssi'])
                for op in info.get('ops', []):
                    key = (op[0], op[1])
                    ops[key] = ops.get(key, 0) + 1
                    if access and op[1] == 0 and op[2] and op[2] != last_window:
                        last_window = op[2]
                        w = bytes.fromhex(op[2]); print(f'  [{time.time() - t0:5.1f}s] window: {op[2]}'); print(f'  magic={w[0]:02X} proto={w[1]} state={w[2]} error={w[3]} frame={w[4]<<8|w[5]} chunk={w[6]<<8|w[7]:#06x} size={w[8]<<8|w[9]} len={w[10]} token={w[11]}')
                        if len(w) >= 30 and (w[6] << 8 | w[7]) == 0xFFFF:
                            pinbits = w[21]
                            pin = lambda n, b: f"{n}:{'H' if pinbits & (1 << b) else '-'}{'L' if pinbits & (2 << b) else '-'}"
                            print(f'  boots={w[31]} (low byte, counts power-ups since flashing)  i2c_attempts={w[20] >> 4}'
                                  f'{"  error 9 = capture interrupted by a reset" if w[3] == 9 else ""}')
                            if w[3] == 9:
                                print(f'  reset cause (byte 27) = 0x{w[27]:02X}: {RESET_CAUSES.get(w[27], "unknown/other")}')
                            print(f'  diag: fvld_isr={w[20] & 1} i2c_idle[SDA:{"H" if w[20] & 2 else "L"} SCL:{"H" if w[20] & 4 else "L"}] fvld_edges={w[22]<<8|w[23]} dma_left={w[24]<<8|w[25]}'
                                  f' frame_count {w[26]:#04x}->{w[27]:#04x} mode_select={w[28]:#04x} uca0_stat={w[29]:#04x}'
                                  f' pins[{pin("FVLD",0)} {pin("PCLK",2)} {pin("P2.0",4)} {pin("P2.1",6)}]')
                            if len(w) >= 32 and w[30] != 0xEE:
                                print(f'  LVLD (P3.2 ADC): max={w[30]}/255 of AVCC'
                                      f' = {w[30]*3.3/256:.2f} V on FET 3.3 V, {w[30]*1.8/256:.2f} V on RF (1.8 V)')
                    if access and ops[key] <= 3:
                        print(f'  {op[0]} result={op[1]} data={op[2]}')
        r.request(23, dword(ROSPEC_ID), check=False)
    finally:
        cleanup(r)
    print(f'mode={args.mode} select={args.select} antenna={args.antenna} over {args.seconds}s:')
    if not seen:
        print('  no tags seen')
    for e, d in seen.items():
        rs = d['rssi']
        rr = f' rssi {min(rs)}..{max(rs)} dBm' if rs else ''
        print(f'  {e}: {d["count"]} reads ({d["count"] / args.seconds:.1f}/s){rr}')
    if access:
        names = {('read', 0): 'Success', ('read', 1): 'NonspecificTagError', ('read', 2): 'NoResponseFromTag', ('read', 3): 'NonspecificReaderError', ('read', 4): 'MemoryOverrun', ('read', 5): 'MemoryLocked',
                 ('write', 0): 'Success', ('write', 1): 'MemoryOverrun', ('write', 2): 'MemoryLocked', ('write', 3): 'InsufficientPower', ('write', 4): 'NonspecificTagError', ('write', 5): 'NoResponseFromTag', ('write', 6): 'NonspecificReaderError'}
        if not ops:
            print('  access op never executed')
        for (kind, res), n in sorted(ops.items()):
            print(f'  {kind}: result {res} ({names.get((kind, res), "?")}) x{n}')


def main():
    p = argparse.ArgumentParser()
    p.add_argument('host')
    p.add_argument('cmd', choices=['caps', 'power', 'specs', 'inv', 'read'])
    p.add_argument('epc', nargs='?')
    p.add_argument('--mode', type=int, default=None, help='RF mode identifier; omit for reader default')
    p.add_argument('--select', action='store_true', help='add the CA01 Select filter camera-reader uses')
    p.add_argument('--seconds', type=float, default=4)
    p.add_argument('--antenna', type=int, default=1)
    p.add_argument('--words', type=int, default=16)
    p.add_argument('--bank', type=int, default=3)
    p.add_argument('--ptr', type=int, default=0)
    p.add_argument('--write', type=lambda v: int(v, 0), default=None)
    p.add_argument('--then-read', type=float, default=None, metavar='S',
                   help='with --write: write for S seconds, then read the window for the rest of --seconds, RF kept on')
    p.add_argument('--readback', action='store_true',
                   help='with --write: also read the window in the same access (one RF session)')
    p.add_argument('--delete', type=lambda v: int(v, 0), default=None)
    a = p.parse_args()
    r = Reader(a.host)
    try:
        if a.cmd == 'caps':
            body, _ = r.request(1, bytes([0]))
            pass
            def walk(data, depth=0):
                for t, b in params(data):
                    if t == 137:  # GeneralDeviceCapabilities
                        model = struct.unpack('>I', b[8:12])[0]
                        n = struct.unpack('>H', b[12:14])[0]
                        print('model', model, 'firmware', b[14:14 + n].decode(errors='replace'))
                    elif t == 143:  # RegulatoryCapabilities
                        walk(b[4:])
                    elif t in (144, 328):  # UHFBandCapabilities, RF mode table
                        walk(b)
                    elif t == 329:
                        mid, flags, m, fwd, spec, bdr, pie, mint, maxt, step = struct.unpack('>IBBBBIIIII', b[:28])
                        print(f'mode {mid:5}: BLF {bdr / 1000:.0f} kHz, M={m} '
                              f'({"FM0" if m == 1 else "Miller"}), Tari {mint / 1000:.2f}-{maxt / 1000:.2f} us')
            walk(body)
        elif a.cmd == 'power':
            # Index -> dBm table from the capabilities, then the current antenna configuration.
            table = {}
            def walk_power(data):
                for t, b in params(data):
                    if t == 143:  # RegulatoryCapabilities
                        walk_power(b[4:])
                    elif t == 144:  # UHFBandCapabilities
                        walk_power(b)
                    elif t == 145:  # TransmitPowerLevelTableEntry
                        idx, val = struct.unpack('>Hh', b[:4])
                        table[idx] = val / 100
            walk_power(r.request(1, bytes([0]))[0])
            if table:
                print(f'reader power range: {min(table.values()):.2f} .. {max(table.values()):.2f} dBm'
                      f' ({len(table)} steps)')
            body, _ = r.request(2, word(0) + bytes([3]) + word(0) + word(0))  # AntennaConfiguration
            for t, b in params(body):
                if t == 222:
                    ant = struct.unpack('>H', b[:2])[0]
                    for pt, pb in params(b[2:]):
                        if pt == 224:  # RFTransmitter
                            hop, ch, pwr = struct.unpack('>HHH', pb[:6])
                            print(f'antenna {ant}: power index {pwr} = {table.get(pwr, "?")} dBm'
                                  f' (hop table {hop}, channel {ch})')
        elif a.cmd == 'specs':
            if a.delete is not None:
                print('delete', a.delete, r.request(21, dword(a.delete), check=False)[1])
            body, _ = r.request(26)
            for t, b in params(body):
                if t == 177:
                    rid, prio, st = struct.unpack('>IBB', b[:6])
                    print(f'ROSpec {rid} (0x{rid:X}) state={st}')
            body, _ = r.request(44)
            for t, b in params(body):
                if t == 207:
                    print(f'AccessSpec {struct.unpack(">I", b[:4])[0]:#x}')
        elif a.cmd == 'inv':
            run(r, a)
        elif a.cmd == 'read':
            switch = None
            if a.write is not None and a.then_read is not None:
                switch = (a.then_read, access_spec(a.antenna, a.epc, a.words, None, a.bank, a.ptr))
            run(r, a, access_spec(a.antenna, a.epc, a.words, a.write, a.bank, a.ptr, a.readback), switch)
    finally:
        r.close()


if __name__ == '__main__':
    main()
