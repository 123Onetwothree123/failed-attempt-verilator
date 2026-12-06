module top (
  input  logic       clock,
  input  logic       reset,
  input  logic [7:0] a,
  input  logic [7:0] b,
  output logic [7:0] y,
  output logic [7:0] q
);
  always @* begin
    y = a & b;
  end

  always_ff @(posedge clock) begin
    if (reset)
      q <= 8'd0;
    else
      q <= y;
  end
endmodule
