module top (
  input  logic       clock,
  input  logic       reset,
  input  logic [7:0] d,
  output logic [7:0] q
);
  always_ff @(posedge clock or posedge reset) begin
    if (reset)
      q <= 8'd0;
    else
      q <= d;
  end
endmodule
