// SignalRGB add-on: shows the SmartDeck panel as a device on the canvas and sends the colours under it to the
// SmartDeck PC agent on this computer (UDP 127.0.0.1:8767). Installed in Documents\WhirlwindFX\Plugins\SmartDeck.
// Packet: "SDC1" + 16x10 RGB samples, row by row.
import udp from "@SignalRGB/udp";

const HOST = "127.0.0.1", PORT = 8767;
const COLS = 16, ROWS = 10, STEP = 4;          // the device covers 64x40; one sample per 4x4
const EVERY_MS = 200;

export function Name() { return "SmartDeck"; }
export function Version() { return "1.0.0"; }
export function Type() { return "network"; }
export function Publisher() { return "SmartDeck"; }
export function Size() { return [COLS * STEP, ROWS * STEP]; }
export function DefaultPosition() { return [0, 0]; }
export function DefaultScale() { return 5.0; }  // the whole 320x200 canvas

const names = [], positions = [];
for (let y = 0; y < ROWS; y++) {
	for (let x = 0; x < COLS; x++) {
		names.push(`Sample ${y * COLS + x + 1}`);
		positions.push([x * STEP + STEP / 2, y * STEP + STEP / 2]);
	}
}
export function LedNames() { return names; }
export function LedPositions() { return positions; }

let socket, last = 0;

export function Initialize() {
	device.setName("SmartDeck");
	device.setSize([COLS * STEP, ROWS * STEP]);
	device.setControllableLeds(names, positions);
	socket = udp.createSocket();
}

export function Render() {
	if (Date.now() - last < EVERY_MS) { return; }
	last = Date.now();
	const packet = [0x53, 0x44, 0x43, 0x31];
	for (const [x, y] of positions) {
		const c = device.color(x, y);
		packet.push(c[0], c[1], c[2]);
	}
	socket.write(packet, HOST, PORT);
}

export function Shutdown() {
	if (socket) { socket.close(); }
}

export function DiscoveryService() {
	this.IconUrl = "";
	this.Initialize = function() { this.announce(); };
	this.Update = function() { this.announce(); };
	this.announce = function() {
		if (service.getController("smartdeck") !== undefined) { return; }
		const panel = { id: "smartdeck", name: "SmartDeck" };
		service.addController(panel);
		service.announceController(panel);
	};
}
