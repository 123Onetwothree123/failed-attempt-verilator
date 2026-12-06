module top (
  input  logic       clock,
  input  logic       reset,
  input  logic       en,
  input  logic [7:0] d,
  output logic [7:0] cnt,
  output logic [7:0] hold,
  output logic [7:0] y
);
  always_ff @(posedge clock) begin
    if (reset) begin
      cnt  <= 8'hA5;
      hold <= 8'd7;
    end else if (en) begin
      cnt  <= cnt + 8'd1;
      hold <= d;
    end
  end
  assign y = cnt + hold;
endmodule
