module top (
  input  logic       clock,
  input  logic       reset,
  input  logic [2:0] sel,
  input  logic [7:0] a,
  input  logic [7:0] b,
  output logic [7:0] y,
  output logic [7:0] q
);
  logic [7:0] c;
  logic [7:0] z;

  always_comb begin
    case (sel)
      3'd0:    c = a + b;
      3'd1:    c = a ^ b;
      3'd2:    c = a & b;
      default: c = 8'h5A;
    endcase

    casez (a[2:0])
      3'b1??:  z = 8'h80;
      3'b01?:  z = 8'h40;
      default: z = 8'h01;
    endcase
  end

  assign y = c ^ z;

  always_ff @(posedge clock) begin
    if (reset)
      q <= 8'd0;
    else
      q <= y;
  end
endmodule
