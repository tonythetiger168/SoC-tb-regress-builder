# SPDX-License-Identifier: Apache-2.0
"""socgen checks that need no simulator: python3 -m unittest discover -s socgen/tests"""
import copy
import os
import re
import sys
import tempfile
import unittest

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
SOCGEN = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(SOCGEN, "lib"))
sys.path.insert(0, SOCGEN)

import spec  # noqa: E402
from spec import SpecError  # noqa: E402

IP_ROOT = os.environ.get("OPEN_IP_ROOT", os.path.join(SOCGEN, "..", "..", "open-ip-portfolio"))
HAVE_IP = os.path.exists(os.path.join(IP_ROOT, "docs", "ip", "GPIO.md"))


def raw(name):
    with open(os.path.join(SOCGEN, "specs", name)) as f:
        return yaml.safe_load(f)


class PhoneSpec(unittest.TestCase):
    """The phone instance must keep the names and map the phone TB uses."""

    @classmethod
    def setUpClass(cls):
        cls.m = spec.load(os.path.join(SOCGEN, "specs", "phone_soc.yaml"))

    def test_counts(self):
        m = self.m
        self.assertEqual(len(m.masters), 15)
        self.assertEqual(m.nch, 32)
        self.assertEqual(len(m.targets), 34)
        names = [t.name for t in m.targets]
        self.assertEqual(names.index("boot_sram"), 32)
        self.assertEqual(names.index("periph"), 33)
        self.assertEqual(len(m.iommus), 6)

    def test_hash_matches_phone_tb(self):
        mem = self.m.memories[0]
        for a in range(0x8000_0000, 0x8100_0000, 0x1000 * 7 + 0x40):
            ch = ((a >> 12) & 31) ^ ((a >> 17) & 31)
            self.assertEqual(spec.chan_of(mem, a), ch, hex(a))
            self.assertEqual(spec.decode(self.m, a), ch)
            off = a - mem.base
            self.assertEqual(spec.local_of(mem, a), (((off >> 17) << 12) | (off & 0xFFF)))

    def test_placement(self):
        t = self.m.targets
        for c in range(16):
            self.assertEqual(t[c].node, (c // 4, 0))
            self.assertEqual(t[16 + c].node, (c // 4, 3))

    def test_apb_slots(self):
        slots = {s.name: s.slot for s in self.m.apb.slots}
        self.assertEqual(slots["gpio"], 0)
        self.assertEqual(slots["apb_ext"], 2)
        self.assertEqual(slots["trng"], 6)
        self.assertEqual([slots[f"{io.name}_regs"] for io in self.m.iommus], list(range(7, 13)))

    def test_latency(self):
        cpu = self.m.masters[0]
        # CPU (1,1) -> lpddr0 (0,0): 2 hops, one way 2*1 + 3*1 + 2*1 = 7
        self.assertEqual(cpu.hops[0], 2)
        self.assertEqual(cpu.req[0], 7)
        self.assertEqual(cpu.ideal[0], 7 + 24 + 7)
        apu = next(x for x in self.m.masters if x.name == "apu")
        self.assertEqual(apu.req[0] - apu.rsp[0], 2)    # IOMMU TLB hit

    def test_path_addrs_decode(self):
        for x in self.m.masters:
            for t, a in zip(self.m.targets, x.path_addr):
                self.assertEqual(spec.decode(self.m, a), t.index, f"{x.name} -> {t.name}")


class Validation(unittest.TestCase):
    def bad(self, mutate, msg):
        r = raw("mini_soc.yaml")
        mutate(r)
        with self.assertRaisesRegex(SpecError, msg):
            spec.elaborate(r)

    def test_mini_ok(self):
        m = spec.elaborate(raw("mini_soc.yaml"))
        self.assertEqual(len(m.scenarios), 2)

    def test_unknown_key(self):
        self.bad(lambda r: r["masters"][0].update(nod=[0, 0]), "unknown key")

    def test_overlap(self):
        self.bad(lambda r: r["slaves"][0].update(base=0x8000_0000), "overlap")

    def test_granule(self):
        self.bad(lambda r: r["memories"][0]["interleave"].update(granule=0x800), "granule")

    def test_slot_clash(self):
        self.bad(lambda r: r["slaves"][1]["peripherals"][1].update(slot=0), "already used")

    def test_region_overlap(self):
        def f(r):
            r["traffic"]["dma"]["region"] = {"offset": "0x600_0000", "size": "0x8000"}
            r["traffic"]["dma"]["targets"] = ["ddr"]
        self.bad(f, "overlap")

    def test_clock(self):
        self.bad(lambda r: r["clock"].update(period_ns=1.0), "2 ns")

    def test_scenario_unknown_master(self):
        self.bad(lambda r: r["scenarios"]["blit"]["masters"].update(gpu="dma"), "not a master")

    def test_block2d_needs_stride(self):
        self.bad(lambda r: r["traffic"]["blk"].pop("stride"), "block2d")

    def test_fixed_beats(self):
        r = raw("mini_soc.yaml")
        r["traffic"]["dma"]["beats"] = 47
        self.assertEqual(spec.elaborate(r).masters[2].traffic.beats, (47, 47))

    def test_32_slots(self):
        r = raw("mini_soc.yaml")
        r["slaves"][1]["size"] = 0x2_0000
        r["slaves"][1]["peripherals"][2]["slot"] = 31
        m = spec.elaborate(r)
        self.assertEqual(m.apb.slots[-1].slot, 31)

    def test_pace_needs_bandwidth(self):
        def f(r):
            r["traffic"]["dma"].pop("bandwidth_mbps", None)
            r["traffic"]["dma"]["pace"] = True
        self.bad(f, "pace needs bandwidth_mbps")

    def test_pace_and_gap(self):
        def f(r):
            r["traffic"]["dma"].update(bandwidth_mbps=400, pace=True, gap=4)
        self.bad(f, "pace and gap")

    def test_crossbar(self):
        r = raw("mini_soc.yaml")
        r["noc"] = {"topology": "crossbar", "timing": {"ni_cycles": 1, "router_cycles": 1, "link_cycles": 1}}
        for x in r["masters"] + r["slaves"]:
            x.pop("node", None)
        r["memories"][0].pop("placement")
        m = spec.elaborate(r)
        self.assertTrue(all(h == 0 for x in m.masters for h in x.hops))


@unittest.skipUnless(HAVE_IP, "open-ip-portfolio checkout not found (set OPEN_IP_ROOT)")
class Generate(unittest.TestCase):
    def test_openip_registers(self):
        import openip
        r = openip.registers(IP_ROOT, "GPIO")
        self.assertEqual(r.id, 0x4750_0200)
        self.assertEqual([x.offset for x in r.regs][:5], [0, 4, 8, 12, 16])

    def test_flags_volatile(self):
        import openip
        r = openip.registers(IP_ROOT, "I2S_Audio")
        f = next(x for x in r.regs if x.name == "FLAGS")
        self.assertTrue(f.volatile)
        self.assertFalse(f.testable)

    def _dev_spec(self, pv):
        r = raw("mini_soc.yaml")
        r["slaves"][1]["peripherals"].append({"name": "sd", "ip": "SD", "slot": 4, "pins_vip": pv})
        return spec.elaborate(r)

    MODEL = """module top_tb; endmodule
module sdc_model #(parameter int NCR = 2) (
  input  logic       clk,
  input  logic       rst_n,
  input  logic       sd_clk,
  input  logic       cmd_m,
  input  logic       cmd_m_oe,
  input  logic [3:0] dat_m,
  input  logic       dat_m_oe,
  output logic       cmd_s,
  output logic       cmd_s_oe,
  output logic [3:0] dat_s,
  output logic [3:0] dat_s_oe
);
endmodule
"""

    def test_pins_vip_from_zip(self):
        import socgen
        import zipfile
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "vips"))
            with zipfile.ZipFile(os.path.join(d, "vips", "SD_Card-UVM-VIP.zip"), "w") as z:
                z.writestr("SD_Card-UVM-VIP/tb/top_tb.sv", self.MODEL)
            m = self._dev_spec({"model": "sdc_model", "vip": "SD_Card-UVM-VIP", "inout": ["cmd", "dat"],
                                "params": {"NCR": 3}})
            out = os.path.join(d, "out")
            socgen.generate(m, out, IP_ROOT, os.path.join(SOCGEN, "specs", "mini_soc.yaml"), False, d)
            sub = open(os.path.join(out, "rtl", "mini_soc_apb_subsys.sv")).read()
            model = open(os.path.join(out, "rtl", "vip", "sdc_model.sv")).read()
            fl = open(os.path.join(out, "sim", "files.f")).read()
        self.assertNotIn("module top_tb", model)
        self.assertIn("sdc_model #(.NCR(3)) u_sd_dev", sub)
        self.assertIn(".cmd_m(sd_cmd)", sub)
        self.assertIn(".dat_m_oe('1)", sub)
        self.assertIn("assign sd_dat[3] = sd_vip_dat_s_oe[3] ? sd_vip_dat_s[3] : 1'bz;", sub)
        self.assertIn("assign sd_cmd[0] = sd_vip_cmd_s_oe[0] ? sd_vip_cmd_s[0] : 1'bz;", sub)
        self.assertIn("rtl/vip/sdc_model.sv", fl)

    def test_pins_vip_slice(self):
        import socgen
        with tempfile.TemporaryDirectory() as d:
            f = os.path.join(d, "m.sv")
            open(f, "w").write(self.MODEL.replace("dat_", "dat0_").replace("[3:0] dat0", "dat0"))
            m = self._dev_spec({"model": "sdc_model", "files": [f],
                                "inout": ["cmd", {"pin": "dat[2]", "port": "dat0"}]})
            out = os.path.join(d, "out")
            socgen.generate(m, out, IP_ROOT, os.path.join(SOCGEN, "specs", "mini_soc.yaml"), False, d)
            sub = open(os.path.join(out, "rtl", "mini_soc_apb_subsys.sv")).read()
        self.assertIn(".dat0_m(sd_dat[2])", sub)
        self.assertIn("assign sd_dat[2] = sd_vip_dat0_s_oe[0] ? sd_vip_dat0_s[0] : 1'bz;", sub)
        self.assertNotIn("assign sd_dat[0]", sub)

    def test_pins_vip_out_oe_names(self):
        import socgen
        with tempfile.TemporaryDirectory() as d:
            f = os.path.join(d, "m.sv")
            open(f, "w").write(self.MODEL.replace("dat_s_oe", "fl_oe").replace("dat_s", "fl_dat"))
            m = self._dev_spec({"model": "sdc_model", "files": [f],
                                "inout": ["cmd", {"pin": "dat", "out": "fl_dat", "oe": "fl_oe"}]})
            out = os.path.join(d, "out")
            socgen.generate(m, out, IP_ROOT, os.path.join(SOCGEN, "specs", "mini_soc.yaml"), False, d)
            sub = open(os.path.join(out, "rtl", "mini_soc_apb_subsys.sv")).read()
        self.assertIn(".dat_m(sd_dat)", sub)
        self.assertIn("assign sd_dat[1] = sd_vip_fl_oe[1] ? sd_vip_fl_dat[1] : 1'bz;", sub)

    def test_pins_vip_out_without_oe(self):
        self.assertRaisesRegex(SpecError, "out and oe go together", self._dev_spec,
                               {"model": "x", "files": ["x.sv"], "inout": [{"pin": "dat", "out": "q"}]})

    def test_mesh_needs_four_vcs(self):
        r = raw("mini_mesh_soc.yaml")
        r["noc"]["num_vc"] = 2
        self.assertRaisesRegex(SpecError, "noc.num_vc: 4", spec.elaborate, r)

    def test_periph_slave_needs_ip_peripheral(self):
        r = raw("mini_soc.yaml")
        r["slaves"].insert(0, {"name": "xip", "kind": "periph", "periph": "nope", "base": 0x3000_0000,
                               "size": 0x10_0000, "node": [0, 0]})
        self.assertRaisesRegex(SpecError, "'nope' is not an ip or rtl peripheral", spec.elaborate, r)
        r["slaves"][0].pop("periph")
        self.assertRaisesRegex(SpecError, "kind periph and periph", spec.elaborate, r)

    @unittest.skipUnless(os.path.exists(os.path.join(IP_ROOT, "rtl", "QSPI_XIP_apb.sv")), "needs open-ip QSPI_XIP")
    def test_periph_slave_xip(self):
        import socgen
        r = raw("mini_soc.yaml")
        r["slaves"].insert(0, {"name": "xip", "kind": "periph", "periph": "qx", "base": 0x3000_0000,
                               "size": 0x10_0000, "node": [0, 0]})
        r["slaves"][2]["peripherals"].append({"name": "qx", "ip": "QSPI_XIP", "slot": 4})
        m = spec.elaborate(r)
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "out")
            socgen.generate(m, out, IP_ROOT, os.path.join(SOCGEN, "specs", "mini_soc.yaml"), False, d)
            sub = open(os.path.join(out, "rtl", "mini_soc_apb_subsys.sv")).read()
            top = open(os.path.join(out, "tb", "mini_soc_tb_top.sv")).read()
            pkg = open(os.path.join(out, "rtl", "mini_soc_pkg.sv")).read()
        self.assertIn("input logic [3:0] qx_axi_arid,", sub)
        self.assertIn(".s_arvalid(qx_axi_arvalid)", sub)
        self.assertIn(".s_rdata(qx_axi_rdata),", sub)          # IP outputs drive the subsystem port directly
        self.assertNotIn("logic [31:0] qx_s_rdata;", sub)
        self.assertIn(".qx_axi_arid(s_if[S_XIP].arid[3:0]),", top)
        self.assertIn(".qx_axi_rdata(s_if[S_XIP].rdata),", top)
        self.assertIn("assign s_if[S_XIP].rid[7:4] = '0;", top)
        self.assertIn('"periph"', pkg)

    def test_pins_vip_bad_slice(self):
        self.assertRaisesRegex(SpecError, "msb < lsb", self._dev_spec,
                               {"model": "x", "files": ["x.sv"], "inout": ["dat[0:3]"]})

    def test_pins_vip_unconnected_input(self):
        import socgen
        with tempfile.TemporaryDirectory() as d:
            f = os.path.join(d, "m.sv")
            open(f, "w").write(self.MODEL.replace("input  logic       sd_clk", "input  logic       sd_clk_x"))
            m = self._dev_spec({"model": "sdc_model", "files": [f], "inout": ["cmd", "dat"]})
            with self.assertRaisesRegex(SpecError, "sd_clk_x.*not connected"):
                socgen.generate(m, os.path.join(d, "out"), IP_ROOT,
                                os.path.join(SOCGEN, "specs", "mini_soc.yaml"), False, d)

    def test_memory_named_dram(self):
        import socgen
        r = raw("mini_soc.yaml")
        r["memories"][0]["name"] = "dram"
        for t in r["traffic"].values():
            t["targets"] = ["dram" if x == "ddr" else x for x in t["targets"]]
        m = spec.elaborate(r)
        with tempfile.TemporaryDirectory() as d:
            socgen.generate(m, d, IP_ROOT, os.path.join(SOCGEN, "specs", "mini_soc.yaml"), False)
            with open(os.path.join(d, "rtl", "mini_soc_pkg.sv")) as f:
                pkg = f.read()
        names = re.findall(r"function automatic \S+(?: \[31:0\])? (\w+)\(", pkg)
        self.assertEqual(len(names), len(set(names)), names)

    def test_generate_phone(self):
        import socgen
        m = spec.load(os.path.join(SOCGEN, "specs", "phone_soc.yaml"))
        with tempfile.TemporaryDirectory() as d:
            socgen.generate(m, d, IP_ROOT, os.path.join(SOCGEN, "specs", "phone_soc.yaml"), False)
            pkg = open(os.path.join(d, "rtl", "phone_soc_pkg.sv")).read()
            for want in ("localparam int NM  = 15", "localparam int NS  = 34", "localparam int S_APB = 33",
                         "localparam int M_CPU = 0", "function automatic int phone_decode",
                         "function automatic int dram_channel", "function automatic int noc_lat",
                         "function automatic int iommu_of"):
                self.assertIn(want, pkg)
            ral = open(os.path.join(d, "tb", "phone_soc_ral_pkg.sv")).read()
            self.assertIn("map.add_submap(iommu_disp_regs.default_map, 'h1000C000)", ral)
            self.assertEqual(len(re.findall(r"add_submap", ral)), 12)    # 13 slots minus the APB VIP


class Mesh(unittest.TestCase):
    """noc.model: mesh -- the generated NoC RTL (nocgen)"""

    def bad(self, mutate, msg):
        r = raw("mini_mesh_soc.yaml")
        mutate(r)
        with self.assertRaisesRegex(SpecError, msg):
            spec.elaborate(r)

    def test_protocols(self):
        m = spec.load(os.path.join(SOCGEN, "specs", "mini_mesh_soc.yaml"))
        self.assertEqual([x.protocol for x in m.masters], ["axi4", "axi4", "axi4", "ahb", "axi4lite"])
        self.assertEqual({t.name: t.protocol for t in m.slaves},
                         {"sram": "axi4", "ahb_ram": "ahb", "lite_ram": "axi4lite", "apb_ram": "apb",
                          "periph": "axi4"})

    def test_mesh_latency_model(self):
        m = spec.load(os.path.join(SOCGEN, "specs", "mini_mesh_soc.yaml"))
        cpu = m.masters[0]
        t = {x.name: x.index for x in m.targets}
        # measured on the RTL: cpu -> ddr0 (1 hop, access 12) 23 cycles; cpu -> ahb_ram (2 hops) 19
        self.assertEqual(cpu.ideal[t["ddr0"]], 23)
        self.assertEqual(cpu.ideal[t["ahb_ram"]], 19)
        self.assertEqual(m.masters[1].ideal[t["ddr2"]], 23)     # the mesh has no IOMMU delay

    def test_protocol_needs_mesh(self):
        self.bad(lambda r: r["noc"].update(model="behavioral"), "needs noc.model: mesh")

    def test_apb_master(self):
        self.bad(lambda r: r["masters"][0].update(protocol="apb"), "protocol")

    def test_orca_size(self):
        self.bad(lambda r: r["noc"].update(rows=5, cols=5), "at most 4x4")

    def test_ni_pow2(self):
        self.bad(lambda r: r["noc"].update(ni={"max_chunks": 6}), "powers of two")

    def test_generate(self):
        import nocgen
        m = spec.load(os.path.join(SOCGEN, "specs", "mini_mesh_soc.yaml"))
        pkg = nocgen.cfg_pkg(m)
        for want in ("package noc_cfg_pkg;", "localparam int NM  = 5;", "localparam int NS  = 9;", "localparam int NGW = 0;",
                     "localparam int EPB = 4;", "mini_mesh_soc_pkg::mmesh_decode(a)"):
            self.assertIn(want, pkg)
        rtl = nocgen.noc_module(m)
        for want in ("module mini_mesh_soc_noc", "noc_ahb2axi #(.IDW(ID_WIDTH)) u_mcu_ahb",
                     "noc_axi2ahb #(.IDW(ID_WIDTH)) u_ahb_ram_ahb", "noc_axi2lite #(.IDW(ID_WIDTH)) u_lite_ram_lite",
                     "axi2apb_bridge #(.IDW(ID_WIDTH)) u_apb_ram_apb", "input  logic ctl_awvalid",
                     "output logic [31:0] apb_ram_paddr", "noc_ni_slv #(.SELF(13), .QD(40)"):
            self.assertIn(want, rtl)
        self.assertEqual(rtl.count("noc_ni_mst #"), 5)
        self.assertEqual(rtl.count("noc_ni_slv #"), 9)


class Chiplet(unittest.TestCase):
    def bad(self, mutate, msg):
        r = raw("chiplet_soc.yaml")
        mutate(r)
        with self.assertRaisesRegex(SpecError, msg):
            spec.elaborate(r)

    def test_paths(self):
        m = spec.load(os.path.join(SOCGEN, "specs", "chiplet_soc.yaml"))
        cpu = m.masters[0]
        t = {x.name: x for x in m.targets}
        # cpu [0,0] die 0 -> gateway [1,1]: 2 hops; die 1 gateway [0,0] -> ddr0 [0,1]: 1 hop
        self.assertEqual(spec.path_hops(m, cpu, t["ddr0"]), 3)
        # measured on the RTL: 45 cycles (27 on one die + 2 x (5 + 4 PHY))
        self.assertEqual(cpu.ideal[t["ddr0"].index], 45)
        self.assertEqual(cpu.ideal[t["sram"].index], 9 + 2 + 1)

    def test_needs_mesh(self):
        self.bad(lambda r: r["noc"].update(model="behavioral"), "needs noc.model: mesh")

    def test_die_range(self):
        self.bad(lambda r: r["masters"][0].update(die=2), "die: 0..1")

    def test_generate(self):
        import nocgen
        m = spec.load(os.path.join(SOCGEN, "specs", "chiplet_soc.yaml"))
        pkg = nocgen.cfg_pkg(m)
        self.assertIn("localparam int NGW = 2;", pkg)
        self.assertIn("function automatic int local_ep", pkg)
        rtl = nocgen.noc_module(m)
        for want in ("noc_mesh #(.NUM_VC(4), .BUF_DEPTH(8), .DIE(1)) u_mesh_d1", "noc_d2d_gw #(.SELF(NM + NS + 1)",
                     "UCIe_top u_ucie0", "noc_d2d_phy #(.DELAY(4)) u_phy", "output logic d2d_up,"):
            self.assertIn(want, rtl)


class Chi(unittest.TestCase):
    """chi: HN-F, RN-F ports, RN-I through the home"""

    def bad(self, mutate, msg):
        r = raw("chi_mesh_soc.yaml")
        mutate(r)
        with self.assertRaisesRegex(SpecError, msg):
            spec.elaborate(r)

    def test_elaborate(self):
        m = spec.load(os.path.join(SOCGEN, "specs", "chi_mesh_soc.yaml"))
        self.assertEqual(m.chi.rn, [0, 1])
        self.assertEqual(m.chi.coh_targets, {0, 1})          # ddr0, ddr1
        self.assertEqual(m.chi.base, 0x8000_0000)
        self.assertIn("coherence", [e.test for e in m.lists["testlist"]])

    def test_needs_section(self):
        self.bad(lambda r: r.pop("chi"), "protocol chi needs a chi section")

    def test_needs_rn(self):
        self.bad(lambda r: [x.update(protocol="axi4") for x in r["masters"][:2]], "at least one master with protocol: chi")

    def test_coherent_is_memory(self):
        self.bad(lambda r: r["chi"].update(coherent=["periph"]), "is not a memory")

    def test_homes(self):
        r = raw("chi_mesh_soc.yaml")
        r["chi"]["home"] = [[1, 0], [0, 1]]
        m = spec.elaborate(r)
        self.assertEqual(len(m.chi.homes), 2)
        self.assertEqual({spec.home_of(m, a) for a in range(0x8000_0000, 0x8001_0000, 0x1000)}, {0, 1})
        self.assertEqual(spec.home_of(m, 0x8000_0000), spec.home_of(m, 0x8000_0FC0))   # 4 KB granule

    def test_latency_model(self):
        # measured on the RTL (path_latency, clean misses with DMT)
        m = spec.load(os.path.join(SOCGEN, "specs", "chi_mesh_soc.yaml"))
        t = {x.name: x.index for x in m.targets}
        self.assertEqual(m.masters[0].ideal[t["ddr0"]], 62)
        self.assertEqual(m.masters[2].ideal[t["ddr1"]], 35)      # RN-I dma via home 1
        m = spec.load(os.path.join(SOCGEN, "specs", "chi_chiplet_soc.yaml"))
        t = {x.name: x.index for x in m.targets}
        self.assertEqual(m.masters[0].ideal[t["ddr0"]], 82)      # die 0 cpu -> die 1 ddr
        self.assertEqual(m.masters[3].ideal[t["ddr0"]], 77)      # die 1 npu via the die-0 home

    def test_home_slots(self):
        m = spec.elaborate(raw("chi_mesh_soc.yaml"))
        self.assertEqual(m.chi.slots, 4)                          # default
        r = raw("chi_mesh_soc.yaml")
        r["chi"]["home_slots"] = 1
        self.assertEqual(spec.elaborate(r).chi.slots, 1)
        self.bad(lambda r: r["chi"].update(home_slots=17), "1 to 16")

    def test_three_homes(self):
        self.bad(lambda r: r["chi"].update(home=[[0, 0], [1, 0], [1, 1]]), "1, 2 or 4 homes")

    def test_home_die(self):
        r = raw("chiplet_soc.yaml")
        r["chi"] = {"home": [{"node": [0, 0], "die": 2}], "coherent": ["ddr"]}
        r["masters"][0]["protocol"] = "chi"
        with self.assertRaisesRegex(SpecError, "die: 0..1"):
            spec.elaborate(r)

    def test_coherence_test_needs_chi(self):
        r = raw("mini_mesh_soc.yaml")
        r["regress"]["lists"]["testlist"].append({"test": "coherence"})
        with self.assertRaisesRegex(SpecError, "needs a chi section"):
            spec.elaborate(r)

    def test_generate(self):
        import nocgen
        m = spec.load(os.path.join(SOCGEN, "specs", "chi_mesh_soc.yaml"))
        pkg = nocgen.cfg_pkg(m)
        for want in ("localparam int NHN = 2;", "localparam int HN_K = 1;", "localparam int RN_EP [NRN] = '{ 0, 1 };", "localparam int CHI_LINES = 16;",
                     "return cacheable(a) ? hn_ep(a) : decode_tgt(a);", "typedef struct packed {", "chi_dat_t;"):
            self.assertIn(want, pkg)
        rtl = nocgen.noc_module(m)
        for want in ("noc_ni_chi #(.SELF(0)) u_ni_cpu0", "noc_ni_chi #(.SELF(1)) u_ni_cpu1",
                     "input  chi_req_t cpu0_txreq_flit", "output chi_snp_t cpu1_rxsnp_flit",
                     "noc_hnf #(.SELF(HN_EP + 0), .QD(64), .NL(CHI_LINES)) u_hnf0", "u_hnf1"):
            self.assertIn(want, rtl)
        self.assertEqual(rtl.count("noc_ni_mst #"), 2)
        tb = nocgen.tb_hookup(m)
        self.assertIn("noc_chi_rnf #(.IDW(ID_WIDTH)) u_cpu0_shim", tb)
        self.assertIn("noc_cfg_pkg::chi_dat_t cpu0_shim_txdat_flit;", tb)
        # the DMA is an ACE-Lite (IO-coherent) port: adapter in the NoC, shim in the bench
        self.assertIn("noc_acelite2axi #(.IDW(ID_WIDTH)) u_dma_acel", rtl)
        self.assertIn("input  logic [3:0] dma_arsnoop", rtl)
        self.assertIn(".s_awnosnp(dma_ax_awnosnp), .s_arnosnp(dma_ax_arnosnp)", rtl)
        self.assertIn(".s_awnosnp(1'b0), .s_arnosnp(1'b0)", rtl)       # the AHB mcu: always via the home
        self.assertIn("noc_axi2acelite #(.IDW(ID_WIDTH)) u_dma_shim", tb)


if __name__ == "__main__":
    unittest.main()


class DramModel(unittest.TestCase):
    """memories[].model: ddr4 puts soc_ddr4_chan on every channel of that memory."""

    def _spec(self, **mem):
        r = raw("mini_soc.yaml")
        r["memories"][0].update(mem)
        return spec.elaborate(r, "mini_soc.yaml")

    def test_default_is_vip(self):
        m = self._spec()
        self.assertTrue(all(t.model == "vip" for t in m.targets if t.kind == "channel"))

    def test_ddr4_params_and_access(self):
        m = self._spec(model="ddr4", timing="ddr4-2666", model_params={"NDEV": 2}, access_cycles=None)
        t = next(t for t in m.targets if t.kind == "channel")
        self.assertEqual(t.model, "ddr4")
        self.assertEqual(t.params["TCK_PS"], 752)
        self.assertEqual(t.params["CL"], 19)
        self.assertEqual(t.params["T_RCD"], 19)       # 14.25 ns / 0.752 ns
        self.assertEqual(t.params["NDEV"], 2)
        self.assertNotIn("_zero_load_ps", t.params)
        self.assertGreater(t.access, 20)              # closed-bank read, derived

    def test_errors(self):
        with self.assertRaises(SpecError):
            self._spec(model="hbm9")
        with self.assertRaises(SpecError):
            self._spec(model_params={"NDEV": 2})                      # needs a DRAM model
        with self.assertRaises(SpecError):
            self._spec(model="ddr4", timing="lpddr5-6400")            # no ddr4 preset
        with self.assertRaises(SpecError):
            self._spec(model="ddr4", model_params={"FOO": 1})

    @unittest.skipUnless(HAVE_IP and os.path.exists(os.path.join(IP_ROOT, "rtl", "DDR4_JEDEC_AXI_top.sv")),
                         "open-ip-portfolio with DDR4_JEDEC_AXI not found")
    def test_generate(self):
        import socgen
        m = self._spec(model="ddr4")
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "out")
            socgen.generate(m, out, IP_ROOT, os.path.join(SOCGEN, "specs", "mini_soc.yaml"), False)
            top = open(os.path.join(out, "tb", "mini_soc_tb_top.sv")).read()
            env = open(os.path.join(out, "tb", "mini_soc_env_pkg.sv")).read()
            pkg = open(os.path.join(out, "rtl", "mini_soc_pkg.sv")).read()
            fl = open(os.path.join(out, "sim", "files.f")).read()
        nch = sum(1 for t in m.targets if t.kind == "channel")
        self.assertEqual(top.count("soc_ddr4_chan #("), nch)
        self.assertIn("dram_ready = 1'b1;", top)
        self.assertIn("bit dram_ready = 1'b0;", pkg)
        self.assertRegex(env, r"NAXI_S = %d;" % (len(m.targets) - nch - sum(1 for t in m.targets if t.kind not in ("channel", "memory", "vip"))))
        for f in ("rtl/ip/ddr4_jedec_ctrl.sv", "rtl/ip/ddr4_dev_model.sv", "rtl/ip/AXI_Async_Bridge_top.sv",
                  "rtl/ip/axi_async_fifo.sv", "vip/dram/soc_ddr4_chan.sv"):
            self.assertIn(f, fl)


class Wide(unittest.TestCase):
    """bus.addr_width > 32: 48-bit physical map on the generated mesh"""

    def bad(self, mutate, msg):
        r = raw("chi_mesh_wide_soc.yaml")
        mutate(r)
        with self.assertRaisesRegex(SpecError, msg):
            spec.elaborate(r)

    def test_elaborate(self):
        m = spec.load(os.path.join(SOCGEN, "specs", "chi_mesh_wide_soc.yaml"))
        self.assertEqual(m.addr_width, 48)
        self.assertEqual(m.chi.base, 0x10_0000_0000)
        for x in m.masters:
            for t, a in zip(m.targets, x.path_addr):
                self.assertEqual(spec.decode(m, a), t.index, f"{x.name} -> {t.name}")

    def test_range(self):
        self.bad(lambda r: r["bus"].update(addr_width=56), "bus.addr_width: 32..52")
        self.bad(lambda r: r["bus"].update(addr_width=36) or r["memories"][0].update(base=0x20_0000_0000),
                 "above the 36-bit address space")

    def test_32bit_master(self):
        self.bad(lambda r: r["masters"][3].update(protocol="ahb"), "AHB-Lite masters have 32-bit addresses")

    def test_32bit_slave_below_4g(self):
        self.bad(lambda r: r["slaves"][2].update(base=0x1_2002_0000), "apb_ram: APB ports have 32-bit addresses")

    def test_needs_mesh(self):
        self.bad(lambda r: r["noc"].update(model="behavioral"), "needs noc.model: mesh")

    def test_generated(self):
        m = spec.load(os.path.join(SOCGEN, "specs", "chi_mesh_wide_soc.yaml"))
        import nocgen
        pkg = nocgen.cfg_pkg(m)
        self.assertIn("localparam int ADDR_W = 48;", pkg)
        rtl = nocgen.noc_module(m)
        self.assertIn("logic [47:0] dma_awaddr", rtl)
        self.assertIn("axi2apb_bridge #(.IDW(ID_WIDTH), .AW(ADDR_W))", rtl)

    def test_32bit_unchanged(self):
        m = spec.load(os.path.join(SOCGEN, "specs", "chi_mesh_soc.yaml"))
        import nocgen
        self.assertIn("localparam int ADDR_W = 32;", nocgen.cfg_pkg(m))
        self.assertNotIn(".AW(", nocgen.noc_module(m))


# project RTL for the ProjectRtl tests: a peripheral with an interrupt, pins and an
# AXI4 manager port, and a PLIC-like 64-bit AXI4-Lite subordinate
FOO_SV = """// a project peripheral
module foo_apb #(
  parameter int N = 2,
  parameter int AW = 32, ID_W = 4
) (
  input  logic          clk, rst_n,
  input  logic          PSEL, PENABLE, PWRITE,
  input  logic [11:0]   PADDR,
  input  logic [31:0]   PWDATA,
  input  logic [3:0]    PSTRB,
  output logic [31:0]   PRDATA,
  output logic          PREADY, PSLVERR,
  output logic          irq,
  input  logic [N-1:0]  pin_in,          // a pin
  output logic          pin_out,
  output logic [ID_W-1:0] m_awid, m_arid,
  output logic [AW-1:0] m_awaddr, m_araddr,
  output logic [7:0]    m_awlen, m_arlen,
  output logic [2:0]    m_awsize, m_arsize,
  output logic [1:0]    m_awburst, m_arburst,
  output logic          m_awvalid, m_arvalid, m_wvalid, m_wlast, m_bready, m_rready,
  input  logic          m_awready, m_arready, m_wready, m_bvalid, m_rvalid, m_rlast,
  output logic [31:0]   m_wdata,
  output logic [3:0]    m_wstrb,
  input  logic [ID_W-1:0] m_bid, m_rid,
  input  logic [1:0]    m_bresp, m_rresp,
  input  logic [31:0]   m_rdata
);
  localparam int L = $clog2(N) + 1;
endmodule
"""
PIC_SV = """module pic_axil #(parameter int NSRC = 7, parameter int NCTX = 2) (
  input  logic clk, rst_n,
  input  logic [11:0] s_awaddr, s_araddr,
  input  logic s_awvalid, s_wvalid, s_bready, s_arvalid, s_rready,
  output logic s_awready, s_wready, s_bvalid, s_arready, s_rvalid,
  input  logic [63:0] s_wdata,
  input  logic [7:0]  s_wstrb,
  output logic [63:0] s_rdata,
  output logic [1:0]  s_bresp, s_rresp,
  input  logic [NSRC:1] src,
  output logic [NCTX-1:0] eip,
  input  logic tick
);
endmodule
"""


class ProjectRtl(unittest.TestCase):
    """rtl: peripherals, kind periph masters, a 64-bit AXI4-Lite interrupt controller"""

    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        with open(os.path.join(self.d.name, "foo.sv"), "w") as f:
            f.write(FOO_SV)
        with open(os.path.join(self.d.name, "pic.sv"), "w") as f:
            f.write(PIC_SV)

    def tearDown(self):
        self.d.cleanup()

    def raw(self):
        r = raw("mini_soc.yaml")
        r["rtl_root"] = "."
        r["noc"]["model"] = "mesh"
        r["scenarios"] = {}
        r["masters"].append({"name": "foo_dma", "node": [1, 1], "traffic": "dma", "kind": "periph", "periph": "foo"})
        r["slaves"].insert(1, {"name": "pic", "kind": "rtl", "protocol": "axi4lite", "base": 0x0C00_0000,
                               "size": 0x1_0000, "node": [0, 0], "access_cycles": 2,
                               "rtl": {"module": "pic_axil", "prefix": "s_", "files": ["pic.sv"], "data_width": 64,
                                       "irq_in": "src", "irq_out": "eip", "pins": {"tick": "1'b1"}}})
        r["slaves"][2]["peripherals"] = [
            {"name": "foo", "slot": 0, "rtl": {"module": "foo_apb", "files": ["foo.sv"], "params": {"N": 3}},
             "pins": {"pin_in": "3'b101"}},
            {"name": "ext", "slot": 1, "vip": "apb"},
            {"name": "foo2", "slot": 5, "rtl": {"module": "foo_apb", "files": ["foo.sv"]},
             "pins": {"pin_in": "{foo_pin_out, 1'b0}"}}]
        r["regress"]["lists"]["testlist"] = [{"test": "smoke", "seeds": 1}, {"test": "irq", "seeds": 1}]
        return r

    def gen(self, r):
        import socgen
        sp = os.path.join(self.d.name, "spec.yaml")
        m = spec.elaborate(r, sp)
        out = os.path.join(self.d.name, "out")
        socgen.generate(m, out, IP_ROOT, sp, False, self.d.name)
        rd = {}
        for k, rel in (("sub", "rtl/mini_soc_apb_subsys.sv"), ("top", "tb/mini_soc_tb_top.sv"),
                       ("pkg", "rtl/mini_soc_pkg.sv"), ("files", "sim/files.f"), ("soc_if", "tb/mini_soc_soc_if.sv"),
                       ("test", "tb/mini_soc_test_pkg.sv"), ("doc", "doc/mini_soc.md")):
            with open(os.path.join(out, rel)) as f:
                rd[k] = f.read()
        return m, rd

    def test_rtlmod(self):
        import rtlmod
        h = rtlmod.parse([os.path.join(self.d.name, "foo.sv")], "foo_apb", {"N": "5"}, "foo")
        self.assertEqual(h.params, {"N": "2", "AW": "32", "ID_W": "4"})
        p = {x.name: x for x in h.ports}
        self.assertEqual((p["pin_in"].dir, p["pin_in"].width), ("input", 5))
        self.assertEqual((p["m_arid"].dir, p["m_arid"].width), ("output", 4))
        self.assertEqual(p["rst_n"].dir, "input")             # second name of a multi-port declaration
        self.assertNotIn("L", p)                              # localparam in the body
        q = {x.name: x for x in rtlmod.parse([os.path.join(self.d.name, "pic.sv")], "pic_axil", {}, "pic").ports}
        self.assertEqual((q["src"].msb, q["src"].lsb, q["src"].width), (7, 1, 7))
        self.assertRaisesRegex(SpecError, "module 'bar' not found", rtlmod.parse,
                               [os.path.join(self.d.name, "foo.sv")], "bar", {}, "x")

    def test_generate(self):
        m, o = self.gen(self.raw())
        self.assertEqual(m.plic.name, "pic")
        # the peripherals: module, parameters, pins, a pin from another slot's output, interrupt
        self.assertIn("foo_apb #(.N(3)) u_foo (", o["sub"])
        self.assertIn(".pin_in(3'b101)", o["sub"])
        self.assertIn(".pin_in({foo_pin_out, 1'b0})", o["sub"])
        self.assertIn(".irq(irq[0])", o["sub"])
        # kind periph master: the m_* port drives the NoC master port; the unused one of foo2 stays inside
        self.assertIn("output logic [3:0] foo_axi_awid,", o["sub"])
        self.assertIn(".m_awvalid(foo_axi_awvalid)", o["sub"])
        self.assertIn(".m_arready(foo_axi_arready)", o["sub"])
        self.assertIn(".foo_axi_awvalid(m_if[M_FOO_DMA].awvalid),", o["top"])
        self.assertIn("assign m_if[M_FOO_DMA].awid[7:4] = '0;", o["top"])
        self.assertIn("assign m_if[M_FOO_DMA].awcache = 4'h0;", o["top"])
        self.assertIn(".m_awready('0)", o["sub"])           # foo2's manager port: tied off
        # interrupt controller: source = slot + 1, the 32-to-64 converter, the context outputs exported
        self.assertIn("assign pic_src[1] = apb_irq[0];   // foo, slot 0", o["top"])
        self.assertIn("assign pic_src[6] = apb_irq[3];   // foo2, slot 5", o["top"])
        self.assertIn("assign pic_src[2] = 1'b0;", o["top"])
        self.assertIn("axil_32to64 u_pic_dw", o["top"])
        self.assertIn(".tick(1'b1)", o["top"])
        self.assertIn("assign soc_if.pic_eip = pic_eip;", o["top"])
        self.assertIn("logic [1:0] pic_eip;", o["soc_if"])
        self.assertIn("rtl/soc/axil_32to64.sv", o["files"])
        self.assertIn("/rtl/ext/foo.sv", o["files"])
        self.assertIn("localparam int IRQ_SRC [NIRQ_SRC] = '{ 1, 6 };", o["pkg"])
        self.assertIn("localparam int IRQC_NCTX = 2;", o["pkg"])
        self.assertIn("class mini_soc_irq_test", o["test"])
        self.assertIn("| 5 | 0x10005000 | foo2 | `foo_apb` | - | pic source 6 |", o["doc"])

    def test_test_pkgs(self):
        r = self.raw()
        with open(os.path.join(self.d.name, "my_tests.sv"), "w") as f:
            f.write("package my_tests; endpackage\n")
        r["regress"]["test_pkgs"] = [{"file": "my_tests.sv", "package": "my_tests"}]
        r["regress"]["lists"]["testlist"].append({"test": "my_thing", "seeds": 1})
        _, o = self.gen(r)
        self.assertIn("import my_tests::*;", o["top"])
        self.assertLess(o["files"].index("tb/my_tests.sv"), o["files"].index("tb/mini_soc_tb_top.sv"))

    def test_errors(self):
        def bad(f, msg):
            r = self.raw()
            f(r)
            self.assertRaisesRegex(SpecError, msg, self.gen, r)
        pic = lambda r: r["slaves"][1]["rtl"]                       # noqa: E731
        bad(lambda r: pic(r).update(data_width=64) or r["slaves"][1].update(protocol="axi4"),
            "data_width: 64 only with protocol: axi4lite")
        bad(lambda r: r["slaves"][2]["peripherals"][2].update(slot=7), "src.*slot")
        bad(lambda r: r["slaves"][2]["peripherals"][0].update(pins={"nope": "1'b0"}), "no input pin 'nope'")
        bad(lambda r: pic(r).update(export=["nope"]), "nope")
        bad(lambda r: r["masters"][-1].update(periph="ext"), "ext")
        bad(lambda r: r.update(bus={"id_width": 2}), "the NoC carries bus.id_width = 2")
