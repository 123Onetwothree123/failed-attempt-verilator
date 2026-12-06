module top (
  input  logic       clock,
  input  logic [7:0] d,
  output logic [7:0] q
);
  always @(posedge clock) begin
    #1 q <= d;
  end
endmodule
