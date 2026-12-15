function peaks = collect_peaks(x, threshold)
%COLLECT_PEAKS Example of MATLAB code that is NOT embedded-deployable as written.
%   It grows an array dynamically, uses find (data-dependent size), a cell
%   array and eval. The analyzer reports each construct with an alternative.
peaks = [];
for k = 2:numel(x) - 1
    if x(k) > x(k-1) && x(k) > x(k+1) && x(k) > threshold
        peaks(end+1) = k;
    end
end
idx = find(x > threshold);
labels = {'low', 'high'};
eval('disp(idx)');
end
