//==============================================================================
// tb_matrix_scan.v
// matrix_scan 的仿真 testbench (无竞争的下降沿 tick 结构):
//   * 从 +STIM=<file> 读逐拍列读数, 每行一个 8 位十六进制值(低有效, 与 col_n 一致)
//     '#' 开头为注释; 空行/无法解析的行跳过。+N=<n> 可限制使用前 n 拍。
//     可选 +RESET_AT=<cycle> 在指定拍(复位后采样拍计数)插入 3 拍同步复位。
//   * 时钟自由运行。一个采样拍 = 一个上升沿; 其前的下降沿备稳 col_n,
//     其后的下降沿所有 DUT 寄存器/帧输出均已稳定, 在此观测, 无 NBA 竞争。
//   * 时序: 采样拍 N(1 起) 采 row (N-1)%8。DUT 帧流水使末行拍 N 的帧
//     在拍 N+1 的上升沿输出, 故在拍 N+1 前的下降沿观测到 frame_valid,
//     trace 中 frame 的 cycle=N+1, latency=1, 每轮恰好一帧。
//   * 输出 JSONL trace 到 +TRACE=<file>, 供 Python 参考模型逐拍比对。
//   * +VCD 时导出 tb_matrix_scan.vcd 波形。
//==============================================================================
`timescale 1ns/1ps

module tb_matrix_scan;

    localparam integer ROW_N   = 8;
    localparam integer COL_N   = 8;
    localparam integer MAX_CYC = 8192;

    reg         clk = 1'b0;
    reg         rst_n;
    reg  [7:0]  col_n;
    wire [7:0]  row_drive;
    wire        frame_valid;
    wire [31:0] frame_id;
    wire [63:0] keys_confirmed;
    wire [63:0] keys_ambiguous;

    integer stim_fd, trace_fd, code, n_stim, reset_at, i, ones, k;
    integer cyc, stim_cyc, scan_row;
    reg [31:0] frames_seen, expect_id;

    reg [511*8-1:0] stim_path;
    reg [511*8-1:0] trace_path;
    reg [255*8-1:0] line;
    reg [7:0]       val;
    reg [7:0]       stim_mem [0:MAX_CYC-1];

    always #5 clk = ~clk;     // 100 MHz

    matrix_scan #(.ROW_N(ROW_N), .COL_N(COL_N)) dut (
        .clk            (clk),
        .rst_n          (rst_n),
        .col_n          (col_n),
        .row_drive      (row_drive),
        .frame_valid    (frame_valid),
        .frame_id       (frame_id),
        .keys_confirmed (keys_confirmed),
        .keys_ambiguous (keys_ambiguous)
    );

    // 在"采样拍 obs_cyc 之前的下降沿"观测 DUT。
    // 此刻稳定的输出反映的是采样拍 (obs_cyc-1) 上升沿之后的状态。
    // sampled_row 由显式扫描相位 scan_row 给出(复位归零), 不用拍号取模。
    // emit_sample=0 时仅收尾取帧, 不产生 sample 事件(用于末轮帧输出拍)。
    task observe;
        input integer obs_cyc;
        input integer emit_sample;
        begin
            if (obs_cyc < 1) disable observe;

            ones = 0;
            for (i = 0; i < ROW_N; i = i + 1)
                if (row_drive[i]) ones = ones + 1;
            if (ones != 1)
                $display("ASSERT_FAIL cycle=%0d row_drive not one-hot: %b",
                         obs_cyc, row_drive);

            if (emit_sample != 0 && trace_fd != 0)
                $fwrite(trace_fd,
                    "{\"event\":\"sample\",\"cycle\":%0d,\"row\":%0d,\"col_n\":\"%08b\",\"pressed\":\"%08b\"}\n",
                    obs_cyc, scan_row, col_n, ~col_n);

            if (frame_valid) begin
                frames_seen = frames_seen + 1;
                if (frame_id != expect_id)
                    $display("ASSERT_FAIL cycle=%0d frame_id=%0d expected=%0d",
                             obs_cyc, frame_id, expect_id);
                expect_id = frame_id + 1;
                if (trace_fd != 0)
                    $fwrite(trace_fd,
                      "{\"event\":\"frame\",\"cycle\":%0d,\"frame_id\":%0d,\"latency\":%0d,\"confirmed\":\"%064b\",\"ambiguous\":\"%064b\"}\n",
                      obs_cyc, frame_id, 1,
                      keys_confirmed, keys_ambiguous);
            end
        end
    endtask

    initial begin
        if ($test$plusargs("VCD")) begin
            $dumpfile("tb_matrix_scan.vcd");
            $dumpvars(0, tb_matrix_scan);
        end

        reset_at = -1;
        if ($value$plusargs("RESET_AT=%d", code)) reset_at = code;

        if (!$value$plusargs("STIM=%s", stim_path)) begin
            $display("ERROR: +STIM=<file> required");
            $finish;
        end
        stim_fd = $fopen(stim_path, "r");
        if (stim_fd == 0) begin
            $display("ERROR: cannot open stim file: %0s", stim_path);
            $finish;
        end
        n_stim = 0;
        while (n_stim < MAX_CYC && $fgets(line, stim_fd)) begin
            for (i = 0; i < 254; i = i + 1) begin
                if (line[i*8] == "#") line[i*8 +: 8] = 8'h00;
            end
            code = $sscanf(line, "%h", val);
            if (code == 1) begin
                stim_mem[n_stim] = val;
                n_stim = n_stim + 1;
            end
        end
        $fclose(stim_fd);

        if ($value$plusargs("N=%d", code)) begin
            if (code < n_stim) n_stim = code;
        end

        trace_fd = 0;
        if ($value$plusargs("TRACE=%s", trace_path))
            trace_fd = $fopen(trace_path, "w");

        // 初始复位 3 个时钟(不消耗激励)
        rst_n       = 1'b0;
        col_n       = 8'hFF;
        stim_cyc    = 0;
        cyc         = 0;
        scan_row    = 0;
        frames_seen = 0;
        expect_id   = 1;
        repeat (3) @(posedge clk);
        @(negedge clk);
        rst_n = 1'b1;                 // 复位释放于下降沿, 下一上升沿采 row0

        // cyc = 即将发生的采样拍号(1..n_stim)。
        // 每拍: 备激励 -> 上升沿采样 -> 下降沿稳定后观测本拍 sample 与帧。
        while (stim_cyc < n_stim) begin
            col_n    = stim_mem[stim_cyc];
            cyc      = cyc + 1;
            stim_cyc = stim_cyc + 1;
            @(posedge clk);           // DUT 在本沿采样 scan_row
            @(negedge clk);
            observe(cyc, 1);
            scan_row = (scan_row + 1) % ROW_N;

            // 中途复位: 本拍采样后无条件插入 3 拍复位(激励不足则提前结束)
            if (reset_at == cyc) begin
                rst_n = 1'b0;
                for (k = 0; k < 3; k = k + 1) begin
                    @(posedge clk);
                    cyc = cyc + 1;
                    if (stim_cyc < n_stim) stim_cyc = stim_cyc + 1;
                end
                @(negedge clk);
                rst_n     = 1'b1;
                expect_id = 1;
                scan_row  = 0;        // 复位后从第一行重新扫
            end
        end

        // 末拍若为末行, 其帧在再下一个沿输出; 补一个沿后只取帧(无 sample)。
        @(posedge clk);
        @(negedge clk);
        observe(cyc + 1, 0);

        $display("SIM_DONE cycles=%0d frames=%0d", cyc, frames_seen);
        if (trace_fd != 0) $fclose(trace_fd);
        $finish;
    end

endmodule
