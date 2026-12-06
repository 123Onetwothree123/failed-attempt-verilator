module top (
  input  logic       clock,
  input  logic       reset,
  input  logic [2:0] sel,
  input  logic [7:0] a,
  input  logic [7:0] b,
  output logic [7:0] q,
  output logic [7:0] y
);
  logic [7:0] ifout;
  logic [7:0] caseout;
  logic [7:0] zout;

  always_comb begin
    if (a > b)
      ifout = a - b;
    else if (a == b)
      ifout = 8'h11;
    else
      ifout = b - a;

    case (sel)
      3'd0:    caseout = a + b;
      3'd1:    caseout = a ^ b;
      3'd2:    caseout = a & b;
      default: caseout = 8'h5A;
    endcase

    casez (a[2:0])
      3'b1??:  zout = 8'h80;
      3'b01?:  zout = 8'h40;
      default: zout = 8'h01;
    endcase
  end

  assign y = ifout ^ caseout ^ zout;

  always_ff @(posedge clock) begin
    if (reset)
      q <= 8'd0;
    else
      q <= y;
  end
endmodule
