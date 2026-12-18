function indep_matlab()
% Independent verification, outside the m2c platform. Uses the original repository files only.
here = fileparts(mfilename('fullpath'));
repo = fullfile(here, 'repo');
fid = fopen(fullfile(here, 'indep_matlab_out.txt'), 'w');
fprintf(fid, 'VERSION %s\n', version);
% 1. original main.m exactly as in the repository (TEST_02), from the repository folder
old = cd(repo);
txt = evalc('run_main(''main'')');
cd(old);
fprintf(fid, 'MAIN %s\n', strtrim(txt));
% 1b. README: "the test file can be chosen by changing line number 5"; variants written to a temp folder
src = fileread(fullfile(repo, 'main.m'));
tmp = tempname; mkdir(tmp);
for t = {'TEST_01','TEST_02','TEST_X1','TEST_X2','TEST_X3','TEST_X4'}
    v = strrep(src, 'TEST_02;', [t{1} ';']);
    f = fopen(fullfile(tmp, 'main_variant.m'), 'w'); fwrite(f, v); fclose(f);
    addpath(tmp); old = cd(repo);
    txt = evalc('run_main(''main_variant'')');
    cd(old); rmpath(tmp); clear main_variant
    fprintf(fid, 'VARIANT %s %s\n', t{1}, strtrim(txt));
end
% 2. goertzel on every test input
addpath(repo);
in = fopen(fullfile(here, 'inputs.txt'));
n = str2double(fgetl(in));
for c = 1:n
    hdr = strsplit(fgetl(in));
    fr = str2double(strsplit(strtrim(fgetl(in))));
    fs = str2double(strtrim(fgetl(in)));
    x = str2double(strsplit(strtrim(fgetl(in))))';
    try
        y = goertzel(fr, fs, x);
        fprintf(fid, 'CASE %s OK %d %d', hdr{1}, size(y, 1), size(y, 2));
        fprintf(fid, ' %.17g', y);
        fprintf(fid, ' REAL %d\n', isreal(y));
    catch e
        fprintf(fid, 'CASE %s ERR %s\n', hdr{1}, e.identifier);
    end
    if strcmp(hdr{1}, '47'), xb = x; frb = fr; fsb = fs; end
end
fclose(in);
% 3. timing on case 47 with timeit (its own warm-up and repetition logic), repeated
f = @() goertzel(frb, fsb, xb);
for r = 1:15
    fprintf(fid, 'TIMEIT %.3f\n', timeit(f) * 1e9);
end
fclose(fid);
end

function run_main(name)
eval(name);
end
