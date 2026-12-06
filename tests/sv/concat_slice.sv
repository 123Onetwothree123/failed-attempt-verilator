module top (
  input  logic        clock,
  input  logic        reset,
  input  logic [7:0]  a,
  input  logic [7:0]  b,
  input  logic [3:0]  nib,
  input  logic [2:0]  idx,
  output logic [15:0] cat,
  output logic [3:0]  sl,
  output logic [15:0] rep,
  output logic [7:0]  q,
  output logic [7:0]  y
);
  always_ff @(posedge clock) begin
    if (reset) begin
      q <= 8'd0;
    end else begin
      q[3:0] <= nib;
      q[7:4] <= q[3:0];
    end
  end

  assign cat = {a, b};
  assign sl  = b[idx +: 4];
  assign rep = {4{nib}};
  assign y   = q ^ cat[7:0] ^ {4'b0, sl} ^ rep[7:0];
endmodule
