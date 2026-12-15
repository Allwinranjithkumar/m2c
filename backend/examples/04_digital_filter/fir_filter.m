function y = fir_filter(x)
%FIR_FILTER 15-tap low-pass FIR filter (Hamming-windowed sinc, cutoff 0.2*fs).
%   Direct-form convolution with zero initial conditions; the output has
%   the same length as the input, like filter(h, 1, x).
arguments
    x (1,128) double {mustBeFinite}
end
h = [0.0021315396 0.0063149441 0 -0.0330176746 -0.0399354370 ...
     0.0771036110 0.2880317172 0.3987425995 0.2880317172 0.0771036110 ...
     -0.0399354370 -0.0330176746 0 0.0063149441 0.0021315396];
N = numel(x);
L = numel(h);
y = zeros(1, N);
for n = 1:N
    acc = 0;
    for k = 1:L
        if n - k + 1 >= 1
            acc = acc + h(k) * x(n - k + 1);
        end
    end
    y(n) = acc;
end
end
