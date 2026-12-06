module top (
  input  logic               clock,
  input  logic               reset,
  input  logic signed [7:0]  sa,
  input  logic signed [7:0]  sb,
  input  logic        [7:0]  ua,
  input  logic        [7:0]  ub,
  input  logic        [2:0]  sh,
  output logic signed [7:0]  qs,
  output logic        [7:0]  qu,
  output logic               lt_s,
  output logic               lt_u,
  output logic        [7:0]  shl_o,
  output logic        [7:0]  shr_o,
  output logic        [7:0]  sar_o
);
  logic signed [7:0] div_s;
  logic signed [7:0] mod_s;
  logic        [7:0] div_u;
  logic        [7:0] mod_u;

  always_comb begin
    div_s = sa / sb;
    mod_s = sa % sb;
    div_u = ua / ub;
    mod_u = ua % ub;
  end

  assign lt_s  = (sa < sb);
  assign lt_u  = (ua < ub);
  assign shl_o = ua << sh;
  assign shr_o = ua >> sh;
  assign sar_o = sa >>> sh;

  always_ff @(posedge clock) begin
    if (reset) begin
      qs <= 8'd0;
      qu <= 8'd0;
    end else begin
      qs <= div_s + mod_s;
      qu <= div_u + mod_u;
    end
  end
endmodule
