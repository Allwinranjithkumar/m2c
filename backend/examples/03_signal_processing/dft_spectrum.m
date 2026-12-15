function [mag, peak_bin, peak_mag] = dft_spectrum(x)
%DFT_SPECTRUM Single-sided magnitude spectrum of a real 64-sample frame.
%   A Hann window is applied before a direct DFT. mag(k) is the amplitude
%   of bin k-1; peak_bin is the 1-based index of the largest bin.
arguments
    x (1,64) double {mustBeFinite}
end
N = numel(x);
M = N / 2 + 1;
w = hann_window(N);
xw = x .* w;
mag = zeros(1, M);
for k = 1:M
    re = 0;
    im = 0;
    for n = 1:N
        ang = 2 * pi * (k - 1) * (n - 1) / N;
        re = re + xw(n) * cos(ang);
        im = im - xw(n) * sin(ang);
    end
    mag(k) = sqrt(re^2 + im^2) / N;
end
mag(2:M-1) = 2 * mag(2:M-1);
[peak_mag, peak_bin] = max(mag);
end

function w = hann_window(N)
%HANN_WINDOW Symmetric Hann window of length N (row vector).
n = 0:N-1;
w = 0.5 - 0.5 * cos(2 * pi * n / (N - 1));
end
