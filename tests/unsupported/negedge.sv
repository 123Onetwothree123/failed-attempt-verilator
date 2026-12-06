module top (
  input  logic       clock,
  input  logic [7:0] d,
  output logic [7:0] q
);
  always_ff @(negedge clock) begin
    q <= d;
  end
endmodule
