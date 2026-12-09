```verilog
// mac8 - first draft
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
    wire [7:0] prod = a * b;

    always @(posedge clk) begin
        if (!rst_n) begin
            acc   <= 24'd0;
            valid <= 1'b0;
        end else if (clr) begin
            acc   <= en ? {16'd0, prod} : 24'd0;
            valid <= en;
        end else if (en) begin
            acc   <= acc + {16'd0, prod};
            valid <= 1'b1;
        end else begin
            valid <= 1'b0;
        end
    end
endmodule
```
