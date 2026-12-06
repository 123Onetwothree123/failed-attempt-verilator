module top (
  input  logic              clock,
  input  logic              reset,
  input  logic signed [3:0] sa,
  input  logic        [3:0] ua,
  input  logic        [7:0] d,
  output logic signed [7:0] sx,
  output logic              lt_neg,
  output logic              lt_u,
  output logic        [7:0] q
);
  assign sx     = sa;
  assign lt_neg = (sa < 4'sd0);
  assign lt_u   = (ua < 4'd9);

  always_ff @(posedge clock) begin
    if (reset)
      q <= 8'd0;
    else
      q <= sx + d + {7'd0, lt_neg};
  end
endmodule
