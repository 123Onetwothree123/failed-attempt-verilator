module top (
  input  logic       clock,
  input  logic       reset,
  input  logic [7:0] a,
  input  logic [7:0] b,
  output logic [7:0] p0,
  output logic [7:0] p1,
  output logic [7:0] p2
);
  logic [7:0] s0;
  logic [7:0] s1;

  always_ff @(posedge clock) begin
    if (reset) begin
      p0 <= 8'd0;
      p1 <= 8'd0;
      p2 <= 8'd0;
      s0 <= 8'd0;
      s1 <= 8'd0;
    end else begin
      p0 <= a + b;
      s0 <= a ^ b;
      p1 <= p0 + s0;
      s1 <= p0 - s0;
      p2 <= p1 + s1;
    end
  end
endmodule
