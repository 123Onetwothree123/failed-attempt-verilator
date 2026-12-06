module top (
  input  logic              clock,
  input  logic              reset,
  input  logic signed [7:0] a,
  input  logic        [7:0] b,
  output logic        [7:0] neg_o,
  output logic        [7:0] not_o,
  output logic        [7:0] mul_o,
  output logic              redand_o,
  output logic              redor_o,
  output logic              redxor_o,
  output logic              land_o,
  output logic              lor_o,
  output logic              lnot_o,
  output logic        [7:0] q
);
  assign neg_o    = -a;
  assign not_o    = ~b;
  assign mul_o    = b * b;
  assign redand_o = &b;
  assign redor_o  = |b;
  assign redxor_o = ^b;
  assign land_o   = a && b;
  assign lor_o    = a || b;
  assign lnot_o   = !a;

  always_ff @(posedge clock) begin
    if (reset)
      q <= 8'd0;
    else
      q <= neg_o ^ not_o ^ mul_o ^ {7'd0, redxor_o} ^ {7'd0, land_o};
  end
endmodule
