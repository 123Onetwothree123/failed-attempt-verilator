module top (
  input  logic              clock,
  input  logic              reset,
  input  logic       [7:0] a,
  input  logic       [2:0] sh,
  output logic       [7:0] shl_o,
  output logic       [7:0] shr_o,
  output logic signed [7:0] sar_o
);
  assign shl_o = a << sh;
  assign shr_o = a >> sh;
  assign sar_o = $signed(a) >>> sh;
endmodule
