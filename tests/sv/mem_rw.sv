module top (
  input  logic       clock,
  input  logic       reset,
  input  logic       we,
  input  logic [3:0] addr,
  input  logic [7:0] wdata,
  input  logic [3:0] raddr,
  output logic [7:0] rdata,
  output logic [7:0] q
);
  logic [7:0] mem [0:15];

  always_ff @(posedge clock) begin
    if (we)
      mem[addr] <= wdata;
  end

  assign rdata = mem[raddr];

  always_ff @(posedge clock) begin
    if (reset)
      q <= 8'd0;
    else
      q <= rdata;
  end
endmodule
