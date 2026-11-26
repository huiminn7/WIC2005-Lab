# WIC2005 netlab: Week 6 VXLAN overlay

<!-- DRAFT written with Claude. Reword the answers in your own voice, then delete this comment. -->

Week 6 files: `overlay.yaml` (final design, fix B), `blackhole.yaml`, `mtu_a.yaml`, `mtu_b.yaml`, `build_overlay.py`, `make_page6.py`, `page6.yaml`, `evidence6/`, and the generated page in `docs/week6/`.

## Week 6: VXLAN overlay lab (Part 7 wrap-up)

### 1. Linux building blocks behind one Mininet host and one cable

A Mininet host is an ordinary process (a shell) running in its own **network namespace**. It gets its own interfaces, addresses, routing table and ARP table, but it shares the filesystem, process list and everything else with the VM. A Mininet cable is a **veth pair**: two virtual interfaces joined back to back, one end moved into each namespace (or attached to the switch). When a link has a bandwidth or delay setting, Mininet adds **tc** queueing rules on the veth.

### 2. MTU and throughput, underlay vs overlay

| Path | Largest ping that works (`-s`) | IP MTU | iperf3 |
|---|---|---|---|
| Underlay (hypervisor to hypervisor) | 1472 | 1500 | 38.7 Gbit/s (5 retransmits) |
| Overlay (VM to VM through VXLAN, tenant MTU 1450) | 1422 (`-s 1423` fails) | 1450 | 3.67 Gbit/s (fix A, 363 retransmits) |
| Overlay with jumbo underlay (fix B, underlay 9000) | 1472 | 1500 | 4.07 Gbit/s (54 retransmits) |

The overlay is 50 bytes smaller because every tenant frame is wrapped in a new outer header before it crosses the underlay: outer Ethernet 14 + outer IPv4 20 + UDP 8 + VXLAN 8 = 50 bytes. (The outer Ethernet header isn't counted in the underlay's 1500-byte MTU, but the inner Ethernet header is, which is why it still comes to 50.) Over IPv6 the outer IP header is 40 bytes instead of 20, so the same tunnel costs 14 + 40 + 8 + 8 = 70 bytes.

The underlay (38.7 Gbit/s, `evidence6/underlay.txt`) is about ten times faster than the overlay. Part of that is the 50 extra bytes and the encapsulation and decapsulation work on every packet. Most of it is that the builder turns off segmentation offload on the VMs, so every overlay TCP segment is a real ~1500-byte packet, while the hypervisors keep offload on and hand the kernel much larger chunks. With a 1450 MTU each packet also carries less data, which is why fix B (tenants back at 1500 over a 9000 underlay) was about 11% faster than fix A.

### 3. Why small pings kept working while TCP almost stopped

A default ping is an 84-byte IP packet, so with 50 bytes of VXLAN it is still far under 1500 and gets through. TCP fills each segment up to the MSS the VM computes from its own 1500-byte MTU, so a full data segment becomes 1550 bytes on the underlay and is dropped. The drop is silent: no ICMP "fragmentation needed" comes back to the VM, so path MTU discovery can't shrink the segments. The handshake (small packets) succeeds, then every full-size segment is lost and retransmitted. In my black hole run (`evidence6/blackhole.txt`), `-s 1422` worked, `-s 1423` was lost, and iperf3 moved 0 bytes with the congestion window stuck at 1.41 KB.

### 4. What a Docker container has that a Mininet host doesn't

A Mininet host only gets its own network namespace. A Docker container also gets its own **root filesystem** from an image (a mount namespace), its own **process tree** (PID namespace), its own hostname (UTS namespace) and IPC namespace, and **cgroup limits** on CPU and memory. So a container carries its own software and can't see the host's processes or files, while every Mininet host sees the same files and programs as the VM.

### 5. VXLAN tunnel vs my Week 5 P4 tunnel

| | VXLAN (Week 6) | P4 `myTunnel` (Week 5) |
|---|---|---|
| Bytes added | 50 (14 + 20 + 8 + 8) | 4 (`proto_id` + `dst_id`), 5 with my `hop_limit` |
| Who must understand it | Only the two VTEPs at the ends. The underlay just routes an ordinary UDP/IP packet. | Every switch on the path, because each one forwards on `dst_id` and must parse the header. |
| What stops loops | The underlay is routed IP, so the outer TTL limits any packet. Inside the overlay, a VTEP never sends a frame that arrived from the tunnel back into the tunnel (split horizon), and each flood is copied once to each remote VTEP. | Nothing in the original program. My Week 5 assignment added a `hop_limit` that each switch decrements and drops at 0. |

So VXLAN costs more bytes but runs over any ordinary IP network, while the P4 header is tiny but needs every switch on the path to run a program that understands it.

## AI use

Level 3 (Open): AI permitted with declaration.

- I created `overlay.yaml` with help from Claude. Claude suggested the design, and I checked that it met the requirements and confirmed it.
- I did `tenant_commands()` and `check_mtu()` in `build_overlay.py` with help from Claude, which wrote the code. I ran and verified it myself.
- Claude helped draft the answers in this README, which I checked against my own evidence and rewrote in my own words.
- I ran every test myself, collected all the evidence in `evidence6/`, and chose fix B.
