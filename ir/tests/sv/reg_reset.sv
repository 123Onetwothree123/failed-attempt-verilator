module top (
  input  logic       clock,
  input  logic       reset,
  input  logic       en,
  input  logic [7:0] d,
  output logic [7:0] q
);
  always_ff @(posedge clock) begin
    if (reset)
      q <= 8'd0;
    else if (en)
      q <= d;
  end
endmodule
