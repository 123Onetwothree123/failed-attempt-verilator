module top (
  input  logic       clock,
  input  logic       reset,
  input  logic [7:0] a,
  input  logic [7:0] b,
  output logic [7:0] q,
  output logic [7:0] r,
  output logic [7:0] s,
  output logic [7:0] y
);
  always_ff @(posedge clock) begin
    automatic logic [7:0] t;
    if (reset) begin
      q <= 8'd0;
      r <= 8'd0;
      s <= 8'd0;
    end else begin
      t = a + b;
      q <= t;
      r <= q + 8'd1;
      s <= t + 8'd1;
    end
  end
  assign y = q ^ r ^ s;
endmodule
