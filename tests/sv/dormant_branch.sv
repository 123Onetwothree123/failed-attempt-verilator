module top (
  input  logic       clock,
  input  logic       reset,
  input  logic       mode,
  input  logic [7:0] a,
  input  logic [7:0] b,
  output logic [7:0] q,
  output logic [7:0] y
);
  logic [7:0] rare;

  always_comb begin
    if (mode)
      rare = a * b;
    else
      rare = a + b;
  end

  always_ff @(posedge clock) begin
    if (reset)
      q <= 8'd0;
    else if (mode)
      q <= q + rare;
    else
      q <= q ^ rare;
  end

  assign y = q + rare;
endmodule
