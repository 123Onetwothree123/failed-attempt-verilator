module top (
  input  logic        clock,
  input  logic        reset,
  input  logic [95:0] a,
  input  logic [95:0] b,
  output logic [96:0] sum,
  output logic [95:0] q,
  output logic [15:0] hi
);
  assign sum = {1'b0, a} + {1'b0, b};
  assign hi  = a[95:80] ^ b[95:80];

  always_ff @(posedge clock) begin
    if (reset)
      q <= 96'd0;
    else
      q <= a ^ b;
  end
endmodule
