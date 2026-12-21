# socgen SoC spec, version 1

One YAML file describes a whole SoC. `socgen.py` validates it and writes the
testbench configuration from it. Sizes and addresses take integers in any
YAML form (`0x8000_0000`, `65536`) or a suffix string (`"64K"`, `"2G"`).
Unknown keys are an error, so a typo never passes silently.

Instances in this repo: `specs/phone_soc.yaml` (15 masters, 6 IOMMUs, 4x4
mesh, 32 LPDDR5 ports) and `specs/mini_soc.yaml` (small, for CI).

## Top level

| Key | Required | Meaning |
|---|---|---|
| `socgen` | yes | schema version, `1` |
| `soc` | yes | `name` (SV identifier, also the output directory), `prefix` (function prefix, default `name`), `desc` |
| `clock` | no | `name` (default `aclk`), `period_ns` (default 2.0, at least 2: the VIPs drive 1 ns after the edge) |
| `bus` | no | `addr_width` (32; 32..52), `data_width` (32), `id_width` (4). Above 32 bits (e.g. 48 for a Sv48 platform): `noc.model: mesh`, masters AXI4 / ACE-Lite / CHI, APB / AHB-Lite / AXI4-Lite slaves and the APB window below 4 GiB, VIP memories (no RTL DRAM / RTL masters / IOMMU); the AXI4 VIP gets `+define+AXI4_AW=<n>`. Example: `specs/chi_mesh_wide_soc.yaml`. |
| `noc` | yes | interconnect, see below |
| `traffic` | no | named traffic profiles masters refer to |
| `masters` | yes | AXI masters |
| `iommus` | no | IOMMUs in front of masters |
| `memories` | no | interleaved memories, one NoC slave port per channel |
| `slaves` | no | other slave ports: `memory`, `apb_bridge`, `vip`, `rtl`, `periph` |
| `rtl_root` | no | directory (relative to the spec file) that the project-RTL paths of `rtl` blocks, `pins_vip.files` and `regress.test_pkgs` are relative to; socgen copies those files into `out/<soc>/rtl/ext/` (tests into `out/<soc>/tb/`) so the output is self-contained. Without it the paths are relative to this repository |
| `register_blocks` | no | register tables for blocks without open-ip RTL |
| `chiplet` | no | two dies joined by UCIe (`noc.model: mesh`), see below |
| `chi` | no | CHI coherence: home node and coherent memory (`noc.model: mesh`), see below |
| `regress` | no | test lists |
| `report` | no | latency report settings |

## `noc`

| Key | Default | Meaning |
|---|---|---|
| `topology` | | `mesh` or `crossbar` (a crossbar is a 1x1 mesh: every path is 0 hops) |
| `rows`, `cols` | | mesh size; nodes are `[x, y]`, x = column, y = row |
| `routing` | `xy` | `xy` (dimension ordered) |
| `timing` | | `ni_cycles`, `router_cycles`, `link_cycles`. One way over `h` hops costs `2*ni + (h+1)*router + h*link`; request and response each pay it. |
| `model` | `behavioral` | `behavioral`: the TB's NoC component routes the traffic. `rtl`: tb_top instantiates `rtl_module` and the component is not built. `mesh`: socgen generates the NoC RTL (`<soc>_noc`, see "Generated NoC" below) and tb_top instantiates it. |
| `rtl_module` | | DUT module name for `model: rtl` |
| `router` | `orca` | `model: mesh`: `orca` = xuanji-core `orca_noc_router` (private, fetched into `ext/` by `scripts/fetch_private_ip.sh`; 2-bit coordinates, so at most 4x4); without the fetch, or with `open`, the open `rtl/noc/noc_router_open.sv` (same ports and routing, no VCs, any mesh size) |
| `buf_depth`, `num_vc` | 8, 4 | `model: mesh`: router input FIFO depth and orca virtual channels. `num_vc` must be 4: each packet travels on the VC of its channel, VC0 = requests (AMBA read / write chunks, CHI REQ), VC1 = responses (AMBA write responses, CHI RSP), VC2 = CHI SNP, VC3 = data (AMBA read data, CHI DAT), so a snoop or a response is never stuck behind a request. `noc_router_open` has no VCs (one FIFO per input) |
| `ni` | | `model: mesh`: `max_bursts` (4, AXI bursts per direction a master NI accepts), `max_chunks` (8, 32-byte chunks per direction in flight per master), `slave_outstanding` (4, bursts a slave NI keeps open at its slave). Powers of two, 2..32 |

With `model: mesh` the `timing` key is not used: the ideal latency tables come
from the generated RTL's measured zero-load timing (one single-beat read =
5 + 4 + 2 x hops + access cycles, plus 2 for each AXI4-Lite adapter on the
path, 4 for AHB-Lite, 5 for APB; writes about 2 more). The mesh has no IOMMU
model, so `tlb_hit_cycles` is not added. `socgen.py --noc-model mesh` builds a
spec on the mesh without editing it: the SoC is renamed `<name>_mesh`, so its
bench and suite sit next to the behavioural one for a latency comparison.

## `traffic.<profile>`

| Key | Default | Meaning |
|---|---|---|
| `read_pct` | 50 | share of reads |
| `beats` | `[1, 16]` | burst length range, INCR, full width |
| `targets` | all memories | slave or memory names this master reaches in the traffic test |
| `outstanding` | 1 | bursts in flight per master (the bundled AXI VIP drives 1) |
| `bandwidth_mbps` | | requested bandwidth; the report shows achieved vs requested |
| `pace` | false | space burst starts so the master issues at `bandwidth_mbps` (bytes x 1000 / MB/s ns per burst); `+SOC_PACE` turns it on for every profile with `bandwidth_mbps`. Not with `gap` |
| `gap` | 0 | idle cycles after each burst |

## `masters[]`

| Key | Default | Meaning |
|---|---|---|
| `name` | | identifier, unique; SV index `M_<NAME>` |
| `node` | | `[x, y]` router |
| `traffic` | | profile name, or an inline profile |
| `iommu` | | name from `iommus` |
| `qos.class` | `nrt` | `rt` (real-time, deadline), `nrt` (throughput), `be` (best effort) |
| `qos.priority` | 0 | 0..15; higher wins slave-port arbitration in the behavioural NoC |
| `qos.latency_target` | | read latency budget in cycles; the report flags any path from this master whose worst percentile is over it |
| `kind` | `vip` | `vip`: AXI master agent drives the port; `rtl`: an IP master (port left to the DUT); `periph`: the AXI4 manager port of an `ip` / `rtl` APB peripheral (a DMA engine), see below |
| `periph`, `prefix` | | `kind: periph` only: the peripheral (by name) and the prefix of its manager pins (default `m_`) |
| `protocol` | `axi4` | protocol of the master port: `axi4`, `axi4lite`, `ahb` (AHB-Lite), `chi` (CHI RN-F, needs the `chi` section), `ace_lite` (ACE-Lite, IO coherent: AXI4 + AxSNOOP / AxDOMAIN / AxBAR). Others than `axi4` need `noc.model: mesh`; the bench drives them from the AXI4 VIP through a test shim (`noc_axi2lite` / `noc_axi2ahb` / the `noc_chi_rnf` cache / `noc_axi2acelite`) |

A `kind: periph` master is the DMA port of a peripheral in the APB subsystem
(the GbE MAC, a USB device, a video capture engine): the peripheral's
`<prefix>aw*`/`w*`/`b*`/`ar*`/`r*` pins become APB-subsystem ports
`<periph>_axi_<sig>` (`<periph>_<grp>_<sig>` when the peripheral has more
than one AXI port, `grp` = the prefix without its `_`), tb_top wires them to
the NoC master port. The protocol is AXI4 (32-bit data); the manager's ID
width must be at most `bus.id_width`. Missing optional request pins
(`awprot`, `awlock`, `awcache`, `awqos`, ...) are driven with their AXI
defaults. The agent on the port is passive: the scoreboard checks every beat
the peripheral moves to or from a memory against the shadow of earlier
writes, and the latency monitor records its transactions. Stimulus comes
from tests that program the peripheral (see `regress.test_pkgs`).

## `iommus[]`

`name`, `tlb_hit_cycles` (added to the request path of its masters),
`tlb_entries`, `regs` (register block name, default `iommu`). Each IOMMU gets
one APB slot in the first `apb_bridge` slave, after its listed peripherals.

## `memories[]`

| Key | Meaning |
|---|---|
| `name`, `kind` | `kind`: `lpddr5`, `ddr`, `hbm` or `sram` (informational; picks the VIP) |
| `base`, `size` | address window |
| `channels` | power of two; channel `c` is NoC slave port `S_<NAME><c>` |
| `interleave.granule` | power of two, at least 4 KB, so a burst never spans channels |
| `interleave.hash` | `none`: `ch = a[g+n-1:g]`; `xor`: `ch = a[g+n-1:g] ^ a[g+2n-1:g+n]` |
| `access_cycles` | zero-load access time, used by the ideal-latency table and the behavioural NoC. With a DRAM `model` it is only the ideal-latency figure (the NoC adds nothing; the DRAM takes its own time) and defaults to a closed-bank read: ACT + tRCD + CL + BL8 + clock crossings |
| `timing` | preset name: informational for `model: vip` (`lpddr5-6400`), the speed bin for `model: ddr4` (`ddr4-3200`, `ddr4-2666`) |
| `placement` | `rows: [..]` and `fill: block` (consecutive channels share a router) or `fill: round_robin`; or `nodes: [[x, y], ...]` one per channel |
| `protocol` | `axi4` (default), `axi4lite`, `ahb` or `apb` for every channel port, as for `slaves[]` |
| `model` | `vip` (default): the AXI slave VIP answers after `access_cycles`. `ddr4`: each channel is `vip/dram/soc_ddr4_chan`, which contains open-ip-portfolio's `AXI_Async_Bridge` clock crossing and `DDR4_JEDEC_AXI` controller, a behavioural PHY and x16 DDR4 devices on their own CK. The devices are `ddr4_dev_model`. A hook for Micron's DDR4 model (used when `scripts/fetch_micron_models.sh` found it) exists but is not yet verified; see `vip/micron/README.md`. The scoreboard still checks the data. `ddr4_dev_model` violations are UVM errors; Micron violation messages fail the run in `regress/regress.py`. Tests start once every channel has finished init |
| `model_params` | `model: ddr4` only. Overrides `soc_ddr4_chan` parameters: `NDEV` (x16 devices per channel), `TCK_PS`, `CL`, `CWL`, `T_*` in nCK. The defaults come from `timing`: `ddr4-3200` (the default) or `ddr4-2666` |

`<prefix>_dram_channel(a)` and `<prefix>_dram_local(a)` (the channel-local
address with the channel bits removed) are generated for each memory.

## `slaves[]`

| Key | Meaning |
|---|---|
| `name`, `kind` | `memory` (VIP memory responder), `apb_bridge`, `vip` (generic AXI slave VIP), `rtl` (an `rtl` block module), `periph` (the AXI port of an APB peripheral) |
| `periph`, `prefix` | `periph` only: the `ip` or `rtl` peripheral (by name) whose AXI4 subordinate pins serve this port, and their prefix (default `s_`). The APB subsystem exports the pins as `<periph>_axi_<sig>` (`<periph>_<grp>_<sig>` when the peripheral has several AXI ports, e.g. a boot ROM `rom_*` and an XIP window `xip_*` of one flash controller: one `periph` slave per prefix) and tb_top wires them to the NoC port; narrower IDs are zero-extended (the port's ID must be at least `bus.id_width` wide). Example: QSPI_XIP's XIP window. The scoreboard has no reference model for it (the media test checks the data), and the NoC model adds no `access_cycles` (the IP takes its own time); `access_cycles` is then only the zero-load latency bound |
| `base`, `size`, `node`, `access_cycles` | as above |
| `slot_size` | `apb_bridge` only: slot window (default 4 KB) |
| `peripherals` | `apb_bridge` only, see below |
| `protocol` | `memory` and `vip` slaves: `axi4` (default), `axi4lite`, `ahb` (AHB-Lite) or `apb` (APB4) port on the generated NoC (`noc.model: mesh`); the bench answers through a shim to the AXI4 memory VIP. `rtl` slaves: `axi4` or `axi4lite`. `apb_bridge` and `periph` slaves are `axi4` |
| `rtl` | `rtl` slaves: the module, see "`rtl` blocks" below |

### `peripherals[]`

| Key | Meaning |
|---|---|
| `name` | instance name |
| `slot` | slot number; default the next free one |
| `ip` | open-ip-portfolio IP name: RTL `rtl/<IP>_apb.sv` + `<IP>_top.sv`, RAL from `docs/ip/<IP>.md` |
| `regs` | a `register_blocks` name: socgen writes an APB register file and its RAL |
| `vip` | `apb`: an APB slave VIP backed by a memory model |
| `params` | wrapper parameter overrides |
| `pins` | pass-through input pin -> SV expression (default `'0`); outputs become wires `<name>_<pin>` |
| `rtl` | instead of `ip` / `regs` / `vip`: the project's own APB peripheral, see "`rtl` blocks" below. Its RAL comes from `ral: <register_blocks name>` (no register RTL is generated for it) |
| `ral` | `rtl` peripherals: the `register_blocks` entry that describes its registers (RAL, ID check of the smoke test); without it the slot has no RAL |
| `pins_vip` | a pin-level device model on the IP's pins (`ip` and `rtl` peripherals), see below |

#### `peripherals[].pins_vip`

Puts a behavioural device (an SD card, a flash, a sensor, a PHY) on an IP's
pins inside the APB subsystem, e.g. open-vip-portfolio's `sdc_model` on SD's
`sd_clk`/`cmd`/`dat`:

```yaml
- {name: sd, ip: SD, pins_vip: {model: sdc_model, vip: SD_Card-UVM-VIP, inout: [cmd, dat]}}
```

| Key | Default | Meaning |
|---|---|---|
| `model` | | device model module name |
| `vip` | | open-vip-portfolio VIP: socgen cuts `module <model>` out of `vips/<vip>/tb/top_tb.sv` (or `vips/<vip>.zip`) into `out/rtl/vip/<model>.sv`; root from `--vip-root` / `OPEN_VIP_ROOT`, default `../open-vip-portfolio` |
| `files` | | instead of `vip`: SV files that define the model (repo-relative or absolute) |
| `params` | | model parameter overrides |
| `inout` | `[]` | the IP's inout pins the model shares (see below): `pin`, a slice `pin[n]` / `pin[msb:lsb]`, or `{pin: "dat[0]", port: dat0}` when the model's port prefix differs (eMMC `emd_model` on bit 0 of eMMC's `dat[7:0]`); `out` / `oe` name the drive and enable outputs when they are not `<port>_s` / `<port>_s_oe` (`{pin: io, out: fl_io, oe: fl_oe}` for `snor_model`); bits outside the slice keep the pull-up |
| `map` | | model port -> IP pin name or SV expression. Model inputs default to the IP pin of the same name; outputs mapped to an IP input pin drive it (not with `pins` on that pin) |
| `clock`, `reset` | `clk`, `rst_n` | model ports tied to the subsystem clock and active-low reset |

An unconnected model input is an error; an unmapped model output is left on a
wire `<name>_vip_<port>`. For each `inout` pin `p` the model's ports are found
by name. With `p_s`/`p_s_oe` outputs the model drives `p` bit by bit when
`p_s_oe` is high; `p_m` gets the resolved wire and `p_m_oe` gets `'1`, so the
model reads the bus as the wire actually is. With an open-drain `p_s_lo` output
the model pulls `p` low, and `p_m_lo` gets `~p`. Otherwise `p` keeps its pull-up.

### `rtl` blocks (project RTL)

An `rtl:` block names a module of the project and its files; socgen reads
the module's ANSI header (`lib/rtlmod.py`: parameters with their defaults,
port directions and widths, `$clog2` and parameter arithmetic in ranges) and
wires it by port name.

```yaml
rtl_root: ..                     # project RTL paths relative to the spec's parent directory
slaves:
  - name: plic                   # PLIC: 64-bit AXI4-Lite, the peripherals' interrupts, contexts out
    kind: rtl
    protocol: axi4lite
    base: 0x0C00_0000
    size: 0x400_0000
    node: [0, 0]
    rtl: {module: plic_axil, prefix: s_, files: [ip/plic/rtl/plic_arb.sv, ip/plic/rtl/plic_top.sv, ip/plic/rtl/plic_axil.sv],
          data_width: 64, irq_in: src, irq_out: eip}
  - name: clint
    kind: rtl
    protocol: axi4lite
    ...
    rtl: {module: clint_axil, prefix: s_, files: [...], data_width: 64, pins: {tick: "1'b1"}, export: [msip, mtip, mtime]}
  - {name: bootrom, kind: periph, periph: fmc, prefix: rom_, base: 0x1800_0000, size: 0x1_0000, node: [1, 1]}
  - name: periph
    kind: apb_bridge
    ...
    peripherals:
      - name: uart0
        slot: 4
        ral: uart16550
        rtl: {module: uart16550_apb, files: [ip/uart16550/rtl/uart16550_fifo.sv, ...]}
        pins: {rxd: "1'b1"}
      - name: fmc
        slot: 7
        ral: fmc
        rtl: {module: fmc_apb, files: [...], params: {ROM_HEX: {file: ip/fmc/sw/boot_rom.hex}}}
        pins_vip: {model: my_flash_pair, files: [verif/soc/my_flash_pair.sv]}
```

| Key | Where | Meaning |
|---|---|---|
| `module` | all | module name |
| `files` | all | SV files, in compile order (packages first), relative to `rtl_root` |
| `params` | all | parameter overrides; `{file: <path>}` passes a file of the project (copied into the output) as a quoted path string, e.g. a `$readmemh` image |
| `clock`, `reset` | all | clock / active-low reset port names (both get the SoC clock and reset); default `clk` / `rst_n`, for a peripheral `PCLK` / `PRESETN` when the module has them |
| `irq` | peripheral | interrupt output port (default `irq` if the module has it; a module without one gets `irq[slot] = 0`) |
| `prefix` | slave | prefix of the AXI pins (default none) |
| `data_width` | slave | 32 (default) or 64. The NoC is 32-bit: a 64-bit `axi4lite` slave gets socgen's converter `rtl/soc/axil_32to64.sv` in front (write data replicated on both lanes, WSTRB on the lane of AWADDR[2]; read data lane selected by ARADDR[2]; one access at a time per direction). 64-bit AXI4 (burst) slaves are not supported |
| `pins` | slave | input port -> SV expression (default `'0`) |
| `irq_in` | slave | input vector that receives the peripheral interrupts: bit `N` = irq of APB slot `N - 1` (the PLIC convention, source 0 reserved). It must reach the highest slot with an interrupt + 1; bits without a peripheral are tied 0. At most one slave has `irq_in`: it is the SoC's interrupt controller (`IRQC_BASE`, the `irq` test) |
| `irq_out` | slave | the interrupt controller's context output vector (bit `c` = context `c`), a SoC port to the CPU |
| `export` | slave | other outputs that are SoC ports to the CPU cluster (a CLINT's `msip`, `mtip`, `mtime`) |
| `fallback`, `filelist`, `apb` | master | as before for `kind: rtl` masters |

Peripheral pins work as for `ip` peripherals: `pins` gives each input an
expression, every output becomes a wire `<name>_<pin>`, and a `pins`
expression may name another slot's output wire (the NC-SI pass-through of a
MAC: `pt_rx_valid: ncsi_pt_rx_valid`). A pin that is an AXI port of a
`periph` master / slave cannot be in `pins`.

The bench has no CPU: the outputs named in `irq_out` and `export`, and the
APB subsystem's interrupt lines, are wires of the interface
`<soc>_soc_if` (`tb/<soc>_soc_if.sv`), which tb_top puts in the config DB as
`"soc_vif"`. `soc_if.irq_force[i]` / `irq_value[i]` override the interrupt
output of mapped APB slot `i` (tests use them to raise one interrupt at a
time); `soc_if.route_done` rises when tb_top's interrupt routing check (it
forces the same lines) is over.

With an interrupt controller, tb_top's routing check also checks that each
peripheral interrupt reaches exactly bit `slot + 1` of `irq_in`, and the
`irq` test (default list) runs every interrupt through the controller over
the NoC: for the `k`-th source, context `k % <contexts>`, priority 1,
threshold 0, enable, raise the peripheral's interrupt, expect exactly that
context output, claim = source, the output drops, release, complete, claim 0.
The register layout is the RISC-V PLIC 1.0.0 one (priority `4*src`, enables
`0x2000 + 0x80*ctx`, threshold / claim `0x20_0000 + 0x1000*ctx`).

## `register_blocks.<name>`

`desc`, and `regs[]`: `name`, `offset`, `access` (`RO`, `RW`, `W1C`, `WO`),
`reset`, `volatile`, `no_rw_test`, `desc`, `fields[]` (`name`, `bits` "msb:lsb" or "n",
`access`, `reset`). Without `fields`, the register is one 32-bit field.
`no_rw_test: true` keeps a register out of the RAL test's write / read-back
(writing it starts an engine, locks the block, or the hardware clamps the
value); its reset value is still checked. For an `rtl` peripheral the block
is only a RAL description: list the ID and the registers with a documented
reset value.

## `regress`

`ral_master` (master whose sequencer runs the RAL frontdoor, default the
first master), `test_pkgs`, and `lists.<listname>[]` of `test`, `seeds`, `plusargs`.
Tests: `smoke`, `ral`, `irq` (needs an interrupt controller, `rtl.irq_in`; in
the default list then), `path_latency`, `traffic`, `scenario`, `cov`, and
`coherence` (needs `chi`; in the default list when `chi` is set).
`test_pkgs: [{file: <path>, package: <name>}]` adds the project's own test
packages (relative to `rtl_root`): socgen copies each into `out/<soc>/tb/`,
compiles it after the generated test package and imports it in tb_top, so
its classes can extend `<soc>_base_test` and use the env, the RAL and
`soc_vif`. A list entry may then name any test `<t>`, run as `<soc>_<t>_test`. Each list
is written to `regress/<soc>_<listname>.txt` in the format `regress/regress.py`
reads. `cov` is the coverage-closure test: every master drives every burst
shape (FIXED, WRAP, narrow, unaligned, partial strobes, 64-beat) to one
target in turn, every RTL slave sees an address-bit walk and 256-beat bursts,
the APB port sees 256-beat and racing bursts, the RAL runs a bit-bash plus a
read of every register, and the NoC and slave VIPs raise READY only after
VALID so the handshake-wait covers fire. Run it with `make cov` (see the
README).

## `report.latency`

| Key | Default | Meaning |
|---|---|---|
| `percentiles` | `[50, 90, 99]` | percentiles per path |
| `split_rw` | true | separate read and write rows |
| `zero_load_slack` | 12 | `path_latency` test: allowed cycles over ideal (plus one per extra beat) |

## What gets generated (`out/<soc>/`)

| File | Content |
|---|---|
| `rtl/<soc>_pkg.sv` | `NM`, `NS`, `M_*`, `S_*`, `S_DEF`, address map, `<prefix>_decode()`, `<prefix>_dram_channel()`, `<prefix>_dram_local()`, node coordinates, `HOPS[m][s]`, `<prefix>_noc_lat(m,s)`, ideal read/write latency tables, `<prefix>_iommu_of(m)`, APB slot map, QoS tables |
| `rtl/<soc>_apb_subsys.sv` | AXI-to-APB bridge, slot decoder, every peripheral wrapper and generated register file |
| `rtl/<soc>_<block>_regs.sv` | APB register file for each `register_blocks` entry |
| `tb/<soc>_ral_pkg.sv` | UVM RAL: one block per APB slot, a top block with the SoC map, AXI adapter |
| `tb/<soc>_env_pkg.sv` | env: master agents, slave agents, behavioural NoC (`model: behavioral`), scoreboard, per-path latency monitor |
| `rtl/noc_cfg_pkg.sv`, `rtl/<soc>_noc.sv` | `model: mesh` only: the generated NoC, see below |
| `tb/<soc>_test_pkg.sv`, `tb/<soc>_tb_top.sv` | tests and top |
| `tb/<soc>_soc_if.sv` | with `rtl` slaves that export outputs or an interrupt controller: the SoC's ports to the CPU, APB interrupt lines and overrides (`soc_vif`) |
| `rtl/ext/...`, `tb/<test_pkg>.sv` | with `rtl_root`: copies of the project RTL, device models, parameter files and test packages the bench uses |
| `sim/files.f`, `socgen.mk` | file list; `make build TB=<soc>` works from the repo root |
| `regress/<soc>_<list>.txt` | regression lists |
| `doc/<soc>.md`, `doc/<soc>_memmap.h`, `doc/<soc>_paths.csv` | address map, mesh placement, ideal latency per path, C header |
| `doc/<soc>_cov_waivers.txt` | coverage points that the SoC cannot reach by construction (constant APB-window address bits, unused ID bits, OKAY/SLVERR-only bridge responses, register bits a field map never drives, IP pins left to the IP's own bench), one regex per line with its reason; `scripts/cov/run_cov.sh` reads it |

## `chiplet` (optional, `noc.model: mesh`)

Two dies, one mesh each (both `rows` x `cols`), joined by a UCIe die-to-die
link. Masters, memories and slaves take `die: 0 | 1` (default 0); `node` is
the router on that die.

| Key | Default | Meaning |
|---|---|---|
| `dies` | | 2 |
| `link` | `ucie` | open-ip-portfolio `UCIe_top` (D2D adapter: 64-byte flits, CRC, Retry) on each die |
| `gateways` | | `[[x, y], [x, y]]`: the router of each die's die-to-die gateway |
| `phy_cycles` | 4 | PHY delay each way (`rtl/noc/noc_d2d_phy.sv`, a behavioural PHY) |
| `retry` | true | UCIe Retry on (`cfg_retry`) |

A flit for an endpoint on the other die is ejected at the local gateway
(`noc_d2d_gw`), carried as one UCIe flit, and injected on the far die. A
cross-die path costs the hops to the local gateway plus the far gateway's hops
to the target, and 5 + `phy_cycles` cycles each way across the link. The
gateways hold every packet that can be in flight (2 x masters x `max_chunks`),
so the link needs no credits and never back-pressures the meshes. The VIPs
start when both adapters reach ACTIVE. `+D2D_ERR_EVERY=<n>` makes the PHY model
corrupt every n-th flit to exercise CRC and Retry; the log ends with the
corrupted-flit and replay counts. `specs/chiplet_soc.yaml` is the example.

## `chi` (optional, `noc.model: mesh`)

CHI coherence on the generated NoC: masters with `protocol: chi` are RN-Fs, the
other masters are RN-Is, and one or more HN-Fs on the mesh are the homes of
the coherent memory.

AXI4, AXI4-Lite and AHB masters are always IO coherent: their accesses to
coherent memory go through the home (ReadOnce / WriteUnique semantics).
`protocol: ace_lite` masters choose per transaction (`noc_acelite2axi`):
inner / outer shareable through the home; non-shareable or system
(ReadNoSnoop / WriteNoSnoop) straight to the slave; WriteLineUnique as a
snooped write; barriers answered once every earlier transaction of that
direction has its response; CleanShared, CleanInvalid and MakeInvalid as a
one-word snooped read of the line (the home writes a dirty line back; the RN-F
copies are not invalidated, so CleanInvalid / MakeInvalid act as CleanShared).
The bench's `noc_axi2acelite` shim marks coherent addresses inner shareable,
others non-shareable or system, and inserts a barrier or CMO every 8 bursts.

| Key | Default | Meaning |
|---|---|---|
| `home` | | the HN-F routers: `[x, y]`, or a list of 1, 2 or 4 homes, each `[x, y]` or `{node: [x, y], die: d}` (chiplet) |
| `coherent` | | memories (or slaves of kind `memory`) the homes keep coherent |
| `cache_lines` | 64 | lines of each RN-F cache (64-byte, direct-mapped, power of two 4..1024); also sizes each snoop filter |
| `home_granule` | 4096 | the homes interleave the address space on this granule (xor-folded); at least 4 KB so an AXI burst never spans two homes |
| `home_slots` | 4 | transactions each home runs at once (1 to 16). Requests are taken in order; one whose snoop-filter set is already in a slot waits, so a line is never in two transactions. 1 is a serial home |
| `dmt` | true | Direct Memory Transfer: memory sends a ReadShared / ReadUnique line straight to the requester |
| `dct` | true | Direct Cache Transfer: a unique owner forwards the line to the requester (SnpSharedFwd / SnpUniqueFwd) |

- RN-F port: the CHI channels TXREQ / TXRSP / TXDAT and RXRSP / RXDAT / RXSNP
  as `noc_cfg_pkg` flit structs (CHI Issue B / C fields, narrowed: node IDs are
  NoC endpoints, a request goes to the home of its address; 256-bit data, a
  line is two DAT flits; valid / ready on TX instead of L-Credits, and the RN-F
  always accepts on RX). In the bench the AXI4 VIP is the CPU and
  `noc_chi_rnf` its cache: MESI (I / SC / UC / UD), ReadShared, ReadUnique,
  CleanUnique, WriteBackFull, Evict, CompAck (to the CompData's HomeNID);
  ReadNoSnp / WriteNoSnpPtl for addresses outside the coherent memory (an
  INCR burst of 32-bit beats as one request per 32-byte half line, carrying
  just the words asked for; other bursts one beat each);
  it answers forwarded snoops with CompData to the requester.
- HN-F (`noc_hnf`): exact inclusive snoop filter for its address slice (a copy
  of every RN-F's tags), one transaction at a time; SnpShared / SnpUnique /
  SnpCleanShared, and the Fwd snoops with `dct`; dirty data written back or
  passed on as UD_PD. With `dmt` the home reads memory with the requester as
  the source; the slave NI returns the data to the requester as CompData.
- RN-I: an AMBA master's chunks to coherent memory go to the address's home,
  which snoops (reads: the unique holder, SnpCleanShared; writes: every
  holder, SnpUnique), writes dirty lines back, and forwards the chunk.
- Chiplet: homes, RN-Fs and the memory may sit on either die; every CHI
  message crosses the UCIe link like any other packet (the gateways are sized
  for the CHI messages in flight too).
- Latency (calibrated on the RTL): via the home, 2 x 5 + 2 x 4 + 1 + 2 x
  (master -> home + home -> slave) + access; a CHI master's miss with DMT is
  10 + 1 + 31 + (master -> home) + (home -> slave) + 4 + (slave -> master) +
  access; without DMT + 32 over the via-home cost; a dirty victim write-back
  adds up to 64. Legs across the link add 5 + `phy_cycles`. `path_latency`
  does not check a CHI master's lower bound (cache hits take 2 cycles).
- `coherence` test: false sharing, dirty lines migrating between caches and
  RN-Is (bursts across line boundaries), producer / consumer for every pair.
  Each home prints `HNF <name> txn= rni= snp= dct= dmt= wb=` at the end.
- `socgen.py --no-direct` builds the same spec with DMT and DCT off as
  `<soc>_nodirect`; `noc_compare.py` charts the difference.

Examples: `specs/chi_mesh_soc.yaml` (two homes on one die),
`specs/chi_chiplet_soc.yaml` (one home and one CPU per die, DDR on die 1).
Not yet: retry and P-Credits, atomics, CMOs, stashing, DMT for RN-I reads.

## Generated NoC (`noc.model: mesh`)

socgen (`lib/nocgen.py`) writes two more files into `rtl/`:

| File | Content |
|---|---|
| `rtl/noc_cfg_pkg.sv` | package `noc_cfg_pkg`: mesh size, endpoint list (masters, then NoC slave ports), the router of each, `decode()` (wraps `<prefix>_decode`), flit and packet formats |
| `rtl/<soc>_noc.sv` | module `<soc>_noc #(ID_WIDTH)`: `clk`, `rst_n`, and one named port group per endpoint, `<name>_<signal>`, in the endpoint's protocol. The NoC is the slave on master ports and the master on slave ports |

The generic RTL it configures is in `rtl/noc/`:

| File | Role |
|---|---|
| `noc_mesh.sv` | MESH_X x MESH_Y routers (orca or `noc_router_open` with `+define+NOC_OPEN_ROUTER`), a node mux per router for the endpoints placed on it |
| `noc_ni_mst.sv` | master NI: AXI4 bursts cut into 32-byte chunks, one single-flit request each; responses back in order |
| `noc_ni_slv.sv` | slave NI: chunks become AXI4 bursts of up to 8 beats, ID 0, `slave_outstanding` in flight |
| `noc_axi2lite.sv` | AXI4 -> AXI4-Lite (slave ports; master-port test shim) |
| `noc_axi2ahb.sv` | AXI4 -> AHB-Lite master, one NONSEQ SINGLE per beat (slave ports; test shim) |
| `noc_ahb2axi.sv` | AHB-Lite slave -> AXI4, one single-beat AXI transfer per AHB transfer (master ports; test shim) |
| `noc_apb2axi.sv` | APB4 slave -> AXI4 (test shim for APB slave ports) |
| `noc_d2d_gw.sv`, `noc_d2d_phy.sv` | chiplet: die-to-die gateway (mesh <-> UCIe adapter) and the behavioural PHY between the two adapters |
| `noc_ni_chi.sv` | CHI: RN-F network interface (CHI channels <-> packets to the home) |
| `noc_hnf.sv` | CHI: home node, snoop filter, RN-I chunks to coherent memory |
| `noc_chi_rnf.sv` | CHI: RN-F cache (AXI4 slave -> cache -> CHI port), the bench's shim for `protocol: chi` |
| `noc_acelite2axi.sv` | ACE-Lite master port -> master NI (shareability, barriers, CMOs; port SVA) |
| `noc_axi2acelite.sv` | AXI4 -> ACE-Lite, the bench's shim for `protocol: ace_lite` |
| `rtl/soc/axi2apb_bridge.sv` | AXI4 -> APB4 on APB slave ports |

Protocol notes: AHB-Lite has no write strobes (a narrow write needs a narrow
HSIZE) and one error response (DECERR and SLVERR both become ERROR, and an AHB
master sees a decode miss as SLVERR). AXI4-Lite master ports use ID 0. Deadlock
freedom is end to end, as in the tv8k mesh: a master NI only issues a chunk
when its response slot is free, and each slave NI queues every chunk all
masters can have in flight (masters x `max_chunks`).

`specs/mini_mesh_soc.yaml` uses every protocol. `+define+NOC_OPEN_ROUTER` (or
building without `ext/xuanji-core`) gives the open router.

## Path latency report

Every simulation prints one `PATHLAT` line per master-target-direction with
traffic (count, min, avg, max, the percentiles, ideal, and the master's
target if any), plus a table in the UVM report. `tools/latency_report.py <log>`
turns them into `path_latency.csv`, `path_latency.md` and an SVG heatmap of
average read latency (masters x targets).
