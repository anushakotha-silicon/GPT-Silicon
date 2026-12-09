```verilog
`timescale 1ns/1ps
// Self-checking testbench for mac8, written from the spec only.
module tb;
    reg clk = 0, rst_n = 0, clr = 0, en = 0;
    reg [7:0] a = 0, b = 0;
    wire [23:0] acc;
    wire valid;
    reg  [23:0] exp_acc;
    reg         exp_valid;
    integer errors = 0, i;

    mac8 dut (.clk(clk), .rst_n(rst_n), .clr(clr), .en(en), .a(a), .b(b),
              .acc(acc), .valid(valid));

    always #5 clk = ~clk;

    // reference model, updated on the same edge as the DUT
    always @(posedge clk) begin
        if (!rst_n)      begin exp_acc <= 0;                     exp_valid <= 0;  end
        else if (clr)    begin exp_acc <= en ? a * b : 24'd0;    exp_valid <= en; end
        else if (en)     begin exp_acc <= exp_acc + a * b;       exp_valid <= 1;  end
        else             begin                                    exp_valid <= 0;  end
    end

    task check;
        begin
            if (acc !== exp_acc || valid !== exp_valid) begin
                errors = errors + 1;
                if (errors <= 5)
                    $display("MISMATCH t=%0t a=%0d b=%0d clr=%b en=%b : acc=%0d exp=%0d valid=%b exp=%b",
                             $time, a, b, clr, en, acc, exp_acc, valid, exp_valid);
            end
        end
    endtask

    task drive(input c, input e, input [7:0] x, input [7:0] y);
        begin
            @(negedge clk); clr = c; en = e; a = x; b = y;
            @(negedge clk); check;
        end
    endtask

    initial begin
        $dumpfile("tb.vcd"); $dumpvars(0, tb);
        repeat (2) @(negedge clk);
        rst_n = 1;
        // directed tests
        drive(1, 1, 8'd3, 8'd4);       // start: 12
        drive(0, 1, 8'd255, 8'd255);   // max operands
        drive(0, 0, 8'd9, 8'd9);       // hold
        drive(1, 0, 8'd1, 8'd1);       // clear without en
        for (i = 0; i < 300; i = i + 1) drive(0, 1, 8'd255, 8'd255); // wrap-around
        // random tests
        for (i = 0; i < 2000; i = i + 1) drive(($random % 16) == 0, $random, $random, $random);
        if (errors == 0) $display("TEST PASSED");
        else             $display("TEST FAILED: %0d mismatches", errors);
        $finish;
    end
endmodule
```
