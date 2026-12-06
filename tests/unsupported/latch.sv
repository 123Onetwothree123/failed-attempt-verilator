module top (
  input  logic       clock,
  input  logic       en,
  input  logic [7:0] a,
  output logic [7:0] y
);
  always_comb begin
    if (en)
      y = a;
  end
endmodule
