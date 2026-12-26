# SPDX-License-Identifier: Apache-2.0
# AMBA SoC UVM testbench -- build and run
#   make build                       compile the SoC testbench (Verilator by default)
#   make run TEST=soc_smoke_test SEED=1
#   make regress                     every suite in regress/suites/, merged coverage + latency report
#   make regress SUITE='amba_*' LEVEL=subsystem PROFILE=nightly
#   make regress LIST=regress/testlist.txt     (legacy single test list)
#   make suites                      list the suites
#   make covmerge DIRS="out1 out2" OUT=cumulative
#   make cov [TB=soc LIST=...]       coverage regression, scored against waivers
#   make vip_build / make vip_run TEST=vip_axi4_loopback_test
#   make build TB=axil / make run TB=axil TEST=axil_loopback_test   (AXI4-Lite VIP)
#   make build TB=<soc> for a socgen-generated bench (socgen/out/<soc>/socgen.mk)
# SIM=verilator (default) | msim | vcs | xrun | questa
#   SIM=msim: minisim (scripts/install_msim.sh), 4-state, run with -xprop by default
#   (MSIM_OPTS=... replaces it); msim compiles at each run, so build only elaborates
SIM      ?= verilator
TEST     ?= soc_smoke_test
SEED     ?= 1
TB       ?= soc
UVM_HOME ?= $(CURDIR)/uvm-core/src
BUILD    := build/$(SIM)/$(TB)
TOP_soc  := soc_tb_top
TOP_vip  := vip_tb_top
TOP_phone := phone_tb_top
TOP_phone_real := phone_tb_top
TOP_phone_aon := phone_aon_tb_top
TOP_axil := axil_tb
TOP_tv8k_noc := tv8k_noc_tb_top
TOP_tv8k_noc_open := tv8k_noc_tb_top
TOP_tv8k_vdec := tv8k_noc_tb_top
TOP_tv8k_npu := tv8k_noc_tb_top
TOP_tv8k_cpu := tv8k_noc_tb_top
-include $(wildcard socgen/out/*/socgen.mk)
TOP_ipcam_ip := ipcam_ip_tb_top
TOP_ipcam_soc_media    := ipcam_soc_tb_top
TOP_ipcam_hd_soc_media := ipcam_hd_soc_tb_top
TOP      := $(TOP_$(TB))
FLIST    := $(or $(FLIST_$(TB)),sim/$(TB).f)
# TB=tv8k_noc needs the xuanji-core router (scripts/fetch_private_ip.sh puts it
# in ext/); without it the build falls back to the open stand-in router
ifeq ($(TB),tv8k_noc)
ifeq ($(wildcard ext/xuanji-core/rtl/noc/orca_noc_router.sv),)
$(info ext/xuanji-core not fetched: building tv8k_noc with the open router (sim/tv8k_noc_open.f))
FLIST    := sim/tv8k_noc_open.f
endif
endif
JOBS     ?= $(shell nproc)
PLUSARGS ?=
# Micron vendor models (scripts/fetch_micron_models.sh): added only to benches
# with a DDR4 channel (memories[].model: ddr4, so the file list has
# soc_ddr4_chan.sv) and only when present; the open models otherwise
MICRON_F ?= $(wildcard ext/micron/micron.f)
MICRON_USE = $(if $(MICRON_F),$(if $(shell grep -l soc_ddr4_chan.sv $(FLIST) 2>/dev/null),$(MICRON_F)))

.PHONY: build run regress cov suites covmerge vip_build vip_run uvm clean
SUITE   ?=
LEVEL   ?=
SOC     ?=
PROFILE ?= default
OUT     ?= regress_out

uvm: $(UVM_HOME)/uvm_pkg.sv
$(UVM_HOME)/uvm_pkg.sv:
	git clone -q --depth 1 --branch 2020.3.1 https://github.com/accellera-official/uvm-core.git uvm-core

ifeq ($(SIM),verilator)
EXE := $(BUILD)/obj/V$(TOP)
build: uvm
	mkdir -p $(BUILD)
	verilator --binary --timing -j $(JOBS) -Wno-fatal -Wno-lint -Wno-style \
	  --timescale 1ns/1ps --top-module $(TOP) -Mdir $(BUILD)/obj +define+UVM_NO_DPI \
	  +incdir+$(UVM_HOME) $(UVM_HOME)/uvm_pkg.sv $(if $(MICRON_USE),-f $(MICRON_USE)) -f $(FLIST) > $(BUILD)/build.log 2>&1 \
	  || (grep -E '^%Error' $(BUILD)/build.log | head -20; exit 1)
RUN_CMD = $(EXE) +UVM_TESTNAME=$(TEST) +verilator+seed+$(SEED) $(PLUSARGS)
else ifeq ($(SIM),msim)
MSIM      ?= msim
MSIM_OPTS ?= -xprop
MSIM_CMD   = $(MSIM) -timescale 1ns/1ps -top $(TOP) -uvm-error-status $(MSIM_OPTS) \
  -uvm -uvm_home $(patsubst %/src,%,$(UVM_HOME)) $(if $(MICRON_USE),-f $(MICRON_USE)) -f $(FLIST)
build: uvm
	mkdir -p $(BUILD)
	$(MSIM_CMD) -elab > $(BUILD)/build.log 2>&1 || (grep -iE 'error|unsupported' $(BUILD)/build.log | head -20; exit 1)
RUN_CMD = $(MSIM_CMD) +UVM_TESTNAME=$(TEST) -seed $(SEED) $(PLUSARGS)
else ifeq ($(SIM),vcs)
build: uvm
	mkdir -p $(BUILD) && cd $(BUILD) && vcs -full64 -sverilog -timescale=1ns/1ps -ntb_opts uvm-1.2 \
	  -top $(TOP) -f $(CURDIR)/$(FLIST) -o simv -l build.log
RUN_CMD = cd $(BUILD) && ./simv +UVM_TESTNAME=$(TEST) +ntb_random_seed=$(SEED) $(PLUSARGS)
else ifeq ($(SIM),xrun)
build: uvm
	mkdir -p $(BUILD) && cd $(BUILD) && xrun -elaborate -uvm -uvmhome CDNS-1.2 -timescale 1ns/1ps \
	  -top $(TOP) -f $(CURDIR)/$(FLIST) -l build.log
RUN_CMD = cd $(BUILD) && xrun -R +UVM_TESTNAME=$(TEST) -svseed $(SEED) $(PLUSARGS)
else ifeq ($(SIM),questa)
build: uvm
	mkdir -p $(BUILD) && cd $(BUILD) && vlib work && vlog -sv -timescale 1ns/1ps \
	  +incdir+$(UVM_HOME) $(UVM_HOME)/uvm_pkg.sv -f $(CURDIR)/$(FLIST) -l build.log
RUN_CMD = cd $(BUILD) && vsim -c -sv_seed $(SEED) $(TOP) +UVM_TESTNAME=$(TEST) $(PLUSARGS) -do "run -all; quit -f"
endif

run:
	$(RUN_CMD)

# HEVC vectors for the tv8k VDEC bench (needs ext/c1p-codec)
TV8K_VDEC_VEC ?= base lft4k lfw4k b10 aq16 w8k10
.PHONY: tv8k_vdec_vec
tv8k_vdec_vec:
	@if [ -d ext/c1p-codec ]; then scripts/tv8k_vdec_prep.sh build/tv8k_vdec_vec $(TV8K_VDEC_VEC); \
	else echo "ext/c1p-codec not fetched: tv8k_vdec suites will not run"; fi

# RISC-V program for the tv8k CPU bench (clang + ld.lld)
.PHONY: tv8k_cpu_sw
tv8k_cpu_sw:
	@if command -v clang >/dev/null && command -v ld.lld >/dev/null; then sw/tv8k_cpu/build.sh $(CURDIR)/build/tv8k_cpu; \
	else echo "clang/ld.lld not found: tv8k_cpu suite will not run"; fi

regress: tv8k_vdec_vec tv8k_cpu_sw
	python3 regress/regress.py --sim $(SIM) --jobs $(JOBS) --profile $(PROFILE) --out $(OUT) \
	  $(if $(LIST),--list $(LIST),) $(foreach s,$(SUITE),--suite '$(s)') $(foreach l,$(LEVEL),--level $(l)) \
	  $(foreach c,$(SOC),--soc $(c))

suites:
	python3 regress/regress.py --list-suites

covmerge:
	python3 regress/covmerge.py $(DIRS) -o $(OUT)

# coverage regression (Verilator): merged, annotated, scored against waivers
cov:
	scripts/cov/run_cov.sh $(TB) $(or $(LIST),regress/testlist.txt)

vip_build:
	$(MAKE) build TB=vip
vip_run:
	$(MAKE) run TB=vip TEST=$(TEST)

clean:
	rm -rf build regress_out
