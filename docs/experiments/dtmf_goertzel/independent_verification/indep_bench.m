function indep_bench()
% Interleaved timing in one session: MATLAB (timeit) and the two C programs (system calls), 21 rounds,
% order rotated each round. Each C run: 1000 warm-up calls, then 5 repetitions of 20000 calls on case 47.
here = fileparts(mfilename('fullpath'));
addpath(fullfile(here, 'repo'));
in = fopen(fullfile(here, 'inputs.txt')); n = str2double(fgetl(in));
for c = 1:n
    hdr = strsplit(fgetl(in)); fr = str2double(strsplit(strtrim(fgetl(in))));
    fs = str2double(strtrim(fgetl(in))); x = str2double(strsplit(strtrim(fgetl(in))))';
    if strcmp(hdr{1}, '47'), break; end
end
fclose(in);
f = @() goertzel(fr, fs, x);
for w = 1:200, f(); end
exe = {fullfile(here, 'b_generated', 'run.exe'), fullfile(here, 'b_optimized', 'run.exe')};
inp = fullfile(here, 'inputs.txt');
out = fopen(fullfile(here, 'indep_bench_out.txt'), 'w');
order = {'m', 'g', 'o'};
for r = 1:21
    for k = 1:3
        what = order{mod(k + r - 2, 3) + 1};
        switch what
            case 'm'
                fprintf(out, 'matlab %d %.3f\n', r, timeit(f) * 1e9);
            otherwise
                e = exe{1 + strcmp(what, 'o')};
                [st, txt] = system(sprintf('"%s" "%s" bench 20000 5', e, inp));
                if st ~= 0, error('C run failed'); end
                v = str2double(strsplit(strtrim(txt)));
                fprintf(out, '%s %d %.3f\n', ifelse(what == 'g', 'c_generated', 'c_optimized'), r, median(v));
        end
    end
end
fclose(out);
end
function s = ifelse(c, a, b)
if c, s = a; else, s = b; end
end
