module top (
  input  logic       clock,
  input  logic       reset,
  input  logic [1:0] idx,
  input  logic [3:0] d,
  output logic [7:0] q
);
  always_ff @(posedge clock) begin
    if (reset)
      q <= 8'd0;
    else
      q[idx +: 4] <= d;
  end
endmodule
