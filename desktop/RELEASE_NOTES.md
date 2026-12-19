## Network Doctor 9.80

#### agent version 2.9.47   ·   mobile 1.95.0

- **New: "One IP range for everything" (Home).** Rakesh, 19 Dec: his Pixel, set to DHCP on FANAIR_OFFICE, came up with 172.16.0.2 / 255.255.0.0 while the office is 192.168.0.0/24. The office router cannot hand that out, so another device answered the phone first - and nothing on the phone, or in a scan of 192.168.0.x, can show which. The router can: the foreign address is in its ARP table with the MAC behind it, and its bridge host table says which physical port that MAC is on. The new screen reads all three and names the device, its MAC and its switch port, in one sentence - and it names the SERVER, not its victim (the box holding x.x.x.1), so the phone that was merely given an address is never blamed. One button then stops any device except the office router giving out addresses, so everything comes back on one range.
- **The same screen lists every fixed IP the router keeps, and marks the ones held by the wrong device** - the state that swapped .13 and .14, and the one where an address kept for a phone ("Admin" on .11) has been taken by a camera. Rename or remove a reservation from there in one click, instead of going into WinBox.

