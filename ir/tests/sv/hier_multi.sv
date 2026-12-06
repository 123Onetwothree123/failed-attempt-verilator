module child (
  input  logic       clk,
  input  logic       reset,
  input  logic       en,
  input  logic [7:0] x,
  output logic [7:0] y
);
  logic [7:0] r;

  always_ff @(posedge clk) begin
    if (reset)
      r <= 8'd0;
    else if (en)
      r <= x;
    else
      r <= r + 8'd1;
  end

  assign y = r ^ x;
endmodule

module top (
  input  logic       clock,
  input  logic       reset,
  input  logic       en0,
  input  logic       en1,
  input  logic [7:0] a,
  input  logic [7:0] b,
  output logic [7:0] y0,
  output logic [7:0] y1,
  output logic [7:0] s
);
  child u0(.clk(clock), .reset(reset), .en(en0), .x(a), .y(y0));
  child u1(.clk(clock), .reset(reset), .en(en1), .x(b), .y(y1));

  assign s = y0 + y1;
endmodule
