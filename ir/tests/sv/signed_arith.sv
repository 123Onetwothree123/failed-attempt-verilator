module top (
  input  logic              clock,
  input  logic              reset,
  input  logic signed [7:0] sa,
  input  logic signed [7:0] sb,
  input  logic        [7:0] ua,
  input  logic        [7:0] ub,
  output logic              lt_s,
  output logic              lt_u,
  output logic signed [7:0] div_s,
  output logic signed [7:0] mod_s,
  output logic signed [7:0] sar_o
);
  assign lt_s  = sa < sb;
  assign lt_u  = ua < ub;
  assign div_s = sa / sb;
  assign mod_s = sa % sb;
  assign sar_o = sa >>> 3;
endmodule
