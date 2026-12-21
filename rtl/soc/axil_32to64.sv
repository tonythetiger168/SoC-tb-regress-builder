// SPDX-License-Identifier: Apache-2.0
// ============================================================================
// axil_32to64 -- AXI4-Lite data-width converter, 32-bit subordinate -> 64-bit
// manager. socgen puts it between a 32-bit AXI4-Lite NoC slave port and an RTL
// slave with rtl.data_width: 64 (e.g. a CLINT / PLIC on the harts' 64-bit
// control port), because the generated NoC is 32-bit.
//   write: the 32-bit word goes on both lanes, WSTRB on the lane of AWADDR[2]
//          (AW and W are taken together, then forwarded together)
//   read : RDATA lane AWADDR[2] of the 64-bit beat
// One write and one read in flight (AXI4-Lite masters of the NoC issue one at
// a time); responses pass through unchanged. AxPROT passes through.
// ============================================================================
module axil_32to64 (
  input  logic        clk,
  input  logic        rst_n,
  // 32-bit subordinate (from the NoC)
  input  logic [31:0] s_awaddr,
  input  logic [2:0]  s_awprot,
  input  logic        s_awvalid,
  output logic        s_awready,
  input  logic [31:0] s_wdata,
  input  logic [3:0]  s_wstrb,
  input  logic        s_wvalid,
  output logic        s_wready,
  output logic [1:0]  s_bresp,
  output logic        s_bvalid,
  input  logic        s_bready,
  input  logic [31:0] s_araddr,
  input  logic [2:0]  s_arprot,
  input  logic        s_arvalid,
  output logic        s_arready,
  output logic [31:0] s_rdata,
  output logic [1:0]  s_rresp,
  output logic        s_rvalid,
  input  logic        s_rready,
  // 64-bit manager (to the slave)
  output logic [31:0] m_awaddr,
  output logic [2:0]  m_awprot,
  output logic        m_awvalid,
  input  logic        m_awready,
  output logic [63:0] m_wdata,
  output logic [7:0]  m_wstrb,
  output logic        m_wvalid,
  input  logic        m_wready,
  input  logic [1:0]  m_bresp,
  input  logic        m_bvalid,
  output logic        m_bready,
  output logic [31:0] m_araddr,
  output logic [2:0]  m_arprot,
  output logic        m_arvalid,
  input  logic        m_arready,
  input  logic [63:0] m_rdata,
  input  logic [1:0]  m_rresp,
  input  logic        m_rvalid,
  output logic        m_rready
);
  // ---------------- write ----------------
  // W_IDLE: take AW and W (both); W_REQ: hold them until the slave took each; W_RSP: B
  typedef enum logic [1:0] { W_IDLE, W_REQ, W_RSP } wst_e;
  wst_e        wst;
  logic        aw_done, w_done;
  logic [31:0] awaddr_q;
  logic [2:0]  awprot_q;
  logic [31:0] wdata_q;
  logic [3:0]  wstrb_q;

  assign s_awready = (wst == W_IDLE) && s_wvalid;
  assign s_wready  = (wst == W_IDLE) && s_awvalid;
  assign m_awaddr  = awaddr_q;
  assign m_awprot  = awprot_q;
  assign m_awvalid = (wst == W_REQ) && !aw_done;
  assign m_wdata   = {wdata_q, wdata_q};
  assign m_wstrb   = awaddr_q[2] ? {wstrb_q, 4'h0} : {4'h0, wstrb_q};
  assign m_wvalid  = (wst == W_REQ) && !w_done;
  assign s_bvalid  = (wst == W_RSP) && m_bvalid;
  assign s_bresp   = m_bresp;
  assign m_bready  = (wst == W_RSP) && s_bready;

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      wst <= W_IDLE; aw_done <= 1'b0; w_done <= 1'b0;
      awaddr_q <= '0; awprot_q <= '0; wdata_q <= '0; wstrb_q <= '0;
    end else begin
      case (wst)
        W_IDLE: if (s_awvalid && s_wvalid) begin
          awaddr_q <= s_awaddr; awprot_q <= s_awprot; wdata_q <= s_wdata; wstrb_q <= s_wstrb;
          aw_done <= 1'b0; w_done <= 1'b0;
          wst <= W_REQ;
        end
        W_REQ: begin
          if (m_awready) aw_done <= 1'b1;
          if (m_wready)  w_done  <= 1'b1;
          if ((aw_done || m_awready) && (w_done || m_wready)) wst <= W_RSP;
        end
        default: if (m_bvalid && s_bready) wst <= W_IDLE;   // W_RSP
      endcase
    end
  end

  // ---------------- read ----------------
  logic r_busy, r_hi;
  assign s_arready = !r_busy && m_arready;
  assign m_arvalid = !r_busy && s_arvalid;
  assign m_araddr  = s_araddr;
  assign m_arprot  = s_arprot;
  assign s_rvalid  = r_busy && m_rvalid;
  assign s_rdata   = r_hi ? m_rdata[63:32] : m_rdata[31:0];
  assign s_rresp   = m_rresp;
  assign m_rready  = r_busy && s_rready;

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      r_busy <= 1'b0; r_hi <= 1'b0;
    end else if (!r_busy) begin
      if (s_arvalid && m_arready) begin r_busy <= 1'b1; r_hi <= s_araddr[2]; end
    end else if (m_rvalid && s_rready) begin
      r_busy <= 1'b0;
    end
  end
endmodule
