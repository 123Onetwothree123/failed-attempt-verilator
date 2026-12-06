module top (
  input  logic       clock,
  input  logic       reset,
  input  logic       mode,
  input  logic [7:0] a,
  input  logic [7:0] b,
  output logic [7:0] t,
  output logic [7:0] u,
  output logic [7:0] y,
  output logic [7:0] q
);
  always_comb begin
    t = a + b;
    if (mode)
      u = t * 8'd2;
    else
      u = t ^ 8'hAA;
    u = u + 8'd1;
  end

  assign y = u ^ t;

  always_ff @(posedge clock) begin
    if (reset)
      q <= 8'd0;
    else
      q <= y;
  end
endmodule
