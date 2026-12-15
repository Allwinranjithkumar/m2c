function [out, clipped] = scale_q15(samples, gain)
%SCALE_Q15 Apply a gain to int16 audio samples with saturation.
%   MATLAB integer arithmetic rounds to nearest and saturates at the class
%   limits; clipped counts the samples that hit a limit.
arguments
    samples (1,32) int16
    gain (1,1) double {mustBeInRange(gain, -8, 8)}
end
out = samples * gain;
clipped = 0;
for k = 1:numel(out)
    if out(k) == intmax('int16') || out(k) == intmin('int16')
        clipped = clipped + 1;
    end
end
end
