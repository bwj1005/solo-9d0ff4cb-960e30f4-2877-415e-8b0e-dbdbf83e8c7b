//==============================================================================
// tb_matrix_scan.v
// matrix_scan(含待机控制)的仿真 testbench (无竞争的下降沿观测结构):
//   * 从 +STIM=<file> 读逐拍列读数, 每行一个 8 位十六进制值(低有效, 与 col_n 一致)
//     '#' 开头为注释; 空行/无法解析的行跳过。+N=<n> 可限制使用前 n 拍。
//     可选 +RESET_AT=<cycle> 在指定拍(复位后采样拍计数)插入 3 拍同步复位。
//   * 时钟自由运行。一个采样拍 = 一个上升沿; 其前的下降沿备稳 col_n,
//     其后的下降沿所有 DUT 寄存器/帧输出均已稳定, 在此观测, 无 NBA 竞争。
//   * 拍号约定: 采样拍 N(1 起)消费第 N 条激励。帧流水使末行拍 N 的帧在
//     拍 N+1 的上升沿后有效, 在拍 N+1 的观测点记录, trace 中 cycle=N+1,
//     latency=1, 每轮恰好一帧(待机轮不出帧)。
//   * 观测点(拍 N 采样上升沿后的下降沿)同时可见:
//       - frame_valid(拍 N 上升沿流水结果) -> frame 事件 cycle=N;
//       - row_drive/standby(拍 N+1 间隔的驱动与模式) -> beat 事件 cycle=N+1,
//         激励取 stim_mem[N](拍 N+1 将采样的列读数)。
//   * 输出 JSONL trace 到 +TRACE=<file>, 供 Python 参考模型逐拍比对。
//   * +VCD 时导出 tb_matrix_scan.vcd 波形。
//   * 断言: row_drive 至多一位有效; frame_valid 与 standby 不重叠;
//     frame_id 连续(复位后从 1 重计); 待机中两次驱动间隔 >= STBY_DIV 拍。
//==============================================================================
`timescale 1ns/1ps

module tb_matrix_scan;

    localparam integer ROW_N   = 8;
    localparam integer COL_N   = 8;
    localparam integer STBY_DIV = 4;
    localparam integer MAX_CYC = 32768;

    reg         clk = 1'b0;
    reg         rst_n;
    reg  [7:0]  col_n;
    wire [7:0]  row_drive;
    wire        standby;
    wire        frame_valid;
    wire [31:0] frame_id;
    wire [63:0] keys_confirmed;
    wire [63:0] keys_ambiguous;

    integer stim_fd, trace_fd, code, n_stim, reset_at, i, k;
    integer cyc, stim_cyc;
    integer seen_standby, last_drive_cyc;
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
        .standby        (standby),
        .frame_valid    (frame_valid),
        .frame_id       (frame_id),
        .keys_confirmed (keys_confirmed),
        .keys_ambiguous (keys_ambiguous)
    );

    function integer popcount;
        input [7:0] v;
        integer k;
        begin
            popcount = 0;
            for (k = 0; k < 8; k = k + 1) popcount = popcount + v[k];
        end
    endfunction

    function integer row_of;
        input [7:0] drive;
        integer k;
        begin
            row_of = -1;
            for (k = 0; k < 8; k = k + 1) if (drive[k]) row_of = k;
        end
    endfunction

    // 发出拍 beat_cyc 的 beat 事件(驱动/模式/激励), 并做行驱动断言。
    // 在拍 beat_cyc-1 的观测点调用(此刻 row_drive/standby 为拍 beat_cyc 的值)。
    task emit_beat;
        input integer beat_cyc;
        input [7:0] beat_col;
        integer r;
        begin
            if (popcount(row_drive) > 1)
                $display("ASSERT_FAIL cycle=%0d row_drive not one-hot-or-zero: %b",
                         beat_cyc, row_drive);
            r = row_of(row_drive);
            if (standby && r >= 0) begin
                if (last_drive_cyc >= 0 && beat_cyc - last_drive_cyc < STBY_DIV)
                    $display("ASSERT_FAIL cycle=%0d standby drives too close: %0d -> %0d",
                             beat_cyc, last_drive_cyc, beat_cyc);
                last_drive_cyc = beat_cyc;
            end
            if (trace_fd != 0)
                $fwrite(trace_fd,
                    "{\"event\":\"beat\",\"cycle\":%0d,\"standby\":%0d,\"row\":%0d,\"drive\":\"%08b\",\"col_n\":\"%08b\"}\n",
                    beat_cyc, standby ? 1 : 0, r, row_drive, beat_col);
        end
    endtask

    // 在拍 obs_cyc 采样上升沿后的下降沿调用:
    //   * 若 frame_valid 有效(拍 obs_cyc 上升沿流水结果) -> frame 事件。
    //   * 随后更新 seen_standby(唤醒帧判据: 自上一帧以来见过待机)。
    task observe_frame;
        input integer obs_cyc;
        begin
            if (frame_valid) begin
                if (standby)
                    $display("ASSERT_FAIL cycle=%0d frame_valid during standby", obs_cyc);
                frames_seen = frames_seen + 1;
                if (frame_id != expect_id)
                    $display("ASSERT_FAIL cycle=%0d frame_id=%0d expected=%0d",
                             obs_cyc, frame_id, expect_id);
                expect_id = frame_id + 1;
                if (trace_fd != 0)
                    $fwrite(trace_fd,
                      "{\"event\":\"frame\",\"cycle\":%0d,\"frame_id\":%0d,\"latency\":%0d,\"confirmed\":\"%064b\",\"ambiguous\":\"%064b\",\"wake\":%0d}\n",
                      obs_cyc, frame_id, 1, keys_confirmed, keys_ambiguous,
                      seen_standby ? 1 : 0);
                seen_standby = 0;
            end
            if (standby) seen_standby = 1;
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
        rst_n        = 1'b0;
        col_n        = 8'hFF;
        stim_cyc     = 0;
        cyc          = 0;
        frames_seen  = 0;
        expect_id    = 1;
        seen_standby = 0;
        last_drive_cyc = -1;
        repeat (3) @(posedge clk);
        @(negedge clk);
        rst_n = 1'b1;                 // 复位释放于下降沿, 下一上升沿采 row0

        // 拍 1 的 beat 事件(复位态: 常规模式, 驱动 row0)
        if (n_stim >= 1) emit_beat(1, stim_mem[0]);

        // cyc = 即将发生的采样拍号(1..n_stim)。
        // 每拍: 备激励 -> 上升沿采样 -> 下降沿观测帧(本拍)与驱动(下一拍)。
        while (stim_cyc < n_stim) begin
            col_n    = stim_mem[stim_cyc];
            cyc      = cyc + 1;
            stim_cyc = stim_cyc + 1;
            @(posedge clk);           // DUT 在本沿采样
            @(negedge clk);
            observe_frame(cyc);       // 帧事件(cycle=cyc, 若有)

            // 下一拍的 beat 事件(复位窗内的拍不采样, 跳过)
            if (cyc + 1 <= n_stim &&
                !(reset_at > 0 && cyc + 1 > reset_at && cyc + 1 <= reset_at + 3))
                emit_beat(cyc + 1, stim_mem[cyc]);

            // 中途复位: 本拍采样后无条件插入 3 拍复位(激励不足则提前结束)
            if (reset_at == cyc) begin
                rst_n = 1'b0;
                for (k = 0; k < 3; k = k + 1) begin
                    @(posedge clk);
                    cyc = cyc + 1;
                    if (stim_cyc < n_stim) stim_cyc = stim_cyc + 1;
                end
                @(negedge clk);
                rst_n        = 1'b1;
                expect_id    = 1;
                seen_standby = 0;
                last_drive_cyc = -1;
                // 复位后首个采样拍的 beat 事件(常规模式, 驱动 row0)
                if (cyc + 1 <= n_stim) emit_beat(cyc + 1, stim_mem[cyc]);
            end
        end

        // 末拍若为末行, 其帧在再下一个沿输出; 补一个沿后只取帧(无 beat)。
        @(posedge clk);
        @(negedge clk);
        observe_frame(cyc + 1);

        $display("SIM_DONE cycles=%0d frames=%0d", cyc, frames_seen);
        if (trace_fd != 0) $fclose(trace_fd);
        $finish;
    end

endmodule
