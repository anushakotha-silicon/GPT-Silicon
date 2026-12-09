The testbench mismatch shows acc growing too slowly: the product wire was declared
8 bits wide, so a*b was truncated to its low byte. The spec requires the full
16-bit product. Fix: widen the product to 16 bits.

```verilog
// mac8 - revision 2: full 16-bit product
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

    always @(posedge clk) begin
        if (!rst_n) begin
            acc   <= 24'd0;
            valid <= 1'b0;
        end else if (clr) begin
            acc   <= en ? {8'd0, prod} : 24'd0;
            valid <= en;
        end else if (en) begin
            acc   <= acc + {8'd0, prod};
            valid <= 1'b1;
        end else begin
            valid <= 1'b0;
        end
    end
endmodule
```
