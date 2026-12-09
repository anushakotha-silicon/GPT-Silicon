// mac8 - ECO: same behaviour, restructured next-state logic
// (used to show re-running changed RTL on a frozen floorplan)
module mac8 (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        clr,
    input  wire        en,
    input  wire [7:0]  a,
    input  wire [7:0]  b,
    output reg  [23:0] acc,
    output reg         valid
);
    wire [15:0] prod = a * b;
    wire [23:0] base = clr ? 24'd0 : acc;
    wire [23:0] nxt  = en ? base + {8'd0, prod} : base;

    always @(posedge clk) begin
        if (!rst_n) begin
            acc   <= 24'd0;
            valid <= 1'b0;
        end else begin
            acc   <= nxt;
            valid <= en;
        end
    end
endmodule
