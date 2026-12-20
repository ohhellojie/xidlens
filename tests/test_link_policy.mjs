import assert from 'node:assert/strict';
import { isRxPipe, linkPolicy } from '../frontend/src/lib/linkPolicy.js';
import { classifyXids } from '../frontend/src/lib/xidPolicy.js';

const hex = n => '0x' + n.toString(16).padStart(8, '0');
const xid = (code, raw = '') => ({ code: String(code), raw });
function packet(code, name, intr, status, link = 5) {
  return xid(code, 'NVRM: Xid (PCI:0000:41:00): ' + code + ', ' + name +
    ' Nonfatal XC1 i0 Link ' + String(link).padStart(2, '0') +
    ' (' + hex(intr) + ' ' + hex(status) + ' 0x00000000)');
}
const down = (reason, link = 5) => packet(149, 'NETIR_LINK_DOWN', (reason << 20) + 17, 0, link);
const previous = reason => packet(149, 'NETIR_LINK_EVT', (reason << 20) + 0x1c6, 0);
const mfde = status => packet(149, 'NETIR_MFDE_EVENT', 20, status, -1);
const src = status => packet(145, 'RLW_SRC_TRACK', 0x04084507, status);
const remap = status => packet(145, 'RLW_REMAP', 4, status);
const side = packet(149, 'NETIR_INT', 24, 0, -1);
const rx = packet(145, 'RLW_RXPIPE', 6, 8);
const check = (want, events, driver = '580.82.07') => {
  assert.equal(linkPolicy(events, driver), want, JSON.stringify(events));
  if (want !== null) {
    assert.equal(classifyXids(events, driver, { strict: true })?.priority, want, JSON.stringify(events));
    assert.equal(classifyXids([...events, xid(999)], driver, { strict: true }), null);
  }
};

check(27, [xid(48), remap(0x80), xid(172)]);
check(28, [xid(94), src(4), xid(137), rx, xid(45), xid(108)]);
check(29, [xid(95), packet(146, 'TLW_TX_PIPE1', 13, 2)]);
check(30, [down(10), src(8), side, xid(154)]);
check(31, [down(2), xid(45)]);
check(32, [down(0x25), src(4), xid(137), rx, xid(94), xid(108)]);
check(33, [previous(0), xid(45)], '574.01');
check(34, [down(15), src(4)]);
check(35, [down(45), xid(45)]);
check(36, [src(8), xid(45)]);
check(37, [remap(0x400), xid(154)]);
check(38, [down(4, 0), side]);
check(39, [down(2, 35), xid(154)]);
check(40, [down(0x20), rx, xid(94)]);
check(41, [previous(0)], 'R565');
check(42, [mfde(7), side]);
check(43, [down(40)]);
check(44, [down(0)]);
check(45, [xid(150), xid(154)]);
check(61, [side, xid(154)]);

// R575 changed both register layout and textual subcode names.
check(27, [xid(48), packet(146, 'TLW_RX', 0x143, 4)], '570.10');
check(28, [xid(94), packet(146, 'TLW_RX_PIPE0', 10, 8)], 'R575');
check(38, [previous(4)], '');
check(38, [down(4)], '');
check(null, [previous(4)], '575');
check(null, [down(4)], '570');
check(null, [previous(4), src(4)], '');
check(null, [xid(94), packet(146, 'TLW_RX_PIPE1', 10, 8)]);
check(null, [xid(95), packet(146, 'TLW_RX_PIPE0', 10, 8)]);
check(null, [xid(48), packet(144, 'SAW_MVB', 1, 3)]);
check(null, [xid(48), packet(144, 'SAW_MVB', 1, 8), xid(45)]);
check(null, [down(4, 36), xid(45)]);
check(null, [down(4, -1), xid(45)]);
check(null, [down(4, 3), src(4)]);
check(null, [down(7)]);
check(null, [side, xid(45)]);
check(null, [mfde(3)]);
check(null, [xid(149, 'NETIR_LINK_DOWN Link 05')]);
check(null, [xid(149, 'NETIR_LINK_DOWN (0x00400011 0x00000000)')]);
check(null, [xid(145, 'RLW_SRC_TRACK ErrorStatus=0x4')]);
check(null, [xid(145), xid(149), xid(45)]);
check(null, [xid(148), xid(154)]);
check(null, [xid(154)]);
check(null, [down(4), down(4)]);
check(null, [xid(48), remap(0x80), remap(0x80)]);
check(null, [xid(79), src(4)]);
assert.equal(linkPolicy([xid(79), src(4)], '580', { strict: false }), 36);
assert.equal(linkPolicy([xid(79), down(15), src(4)], '580', { strict: false }), 34);
assert.equal(linkPolicy([xid(79), down(4)], '580', { strict: false }), null);
assert.equal(isRxPipe(rx, '575.01'), true);
assert.equal(isRxPipe(rx, '570.01'), false);
assert.equal(isRxPipe(xid(145, 'RLW_RXPIPE IntrInfo=0xC2 Error Status=0x8'), '570'), true);
assert.equal(isRxPipe(packet(145, 'RLW_RXPIPE', 6, 4), '580'), false);
