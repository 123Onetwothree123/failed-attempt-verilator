module top (
  input  logic       clock,
  input  logic       reset,
  input  logic [7:0] a,
  input  logic [7:0] b,
  input  logic       s,
  output logic [7:0] sum,
  output logic [7:0] xr,
  output logic [7:0] y
);
  assign sum = a + b;
  assign xr  = a ^ b;
  assign y   = s ? sum : xr;
endmodule
