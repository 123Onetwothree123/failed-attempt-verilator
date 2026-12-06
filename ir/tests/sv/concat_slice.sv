module top (
  input  logic       clock,
  input  logic       reset,
  input  logic [7:0] a,
  input  logic [7:0] b,
  input  logic [2:0] idx,
  output logic [15:0] cat,
  output logic [3:0]  nib,
  output logic [7:0]  q
);
  assign cat = {a, b};
  assign nib = b[idx +: 4];

  always_ff @(posedge clock) begin
    if (reset) begin
      q <= 8'd0;
    end else begin
      q[3:0] <= a[3:0];
      q[7:4] <= q[3:0];
    end
  end
endmodule
