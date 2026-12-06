module top (
  input  logic       clock,
  input  logic       reset,
  input  logic       sel,
  input  logic [7:0] a,
  input  logic [7:0] b,
  output logic [7:0] y,
  output logic [7:0] q
);
  always_comb begin
    y = a + b;
    y = y ^ 8'h5A;
    if (sel)
      y = y + 8'd1;
  end

  always_ff @(posedge clock) begin
    if (reset)
      q <= 8'd0;
    else
      q <= y;
  end
endmodule
