module top (
  input  logic       clock,
  input  logic       reset,
  input  logic [1:0] sel,
  output logic [7:0] q
);
  always_ff @(posedge clock) begin
    if (reset) begin
      q <= 8'd0;
    end else begin
      casez (sel)
        2'b1?:  q <= 8'h11;
        2'b11:  q <= 8'h22;
        2'b01:  q <= 8'h33;
        default: q <= 8'h44;
      endcase
    end
  end
endmodule
