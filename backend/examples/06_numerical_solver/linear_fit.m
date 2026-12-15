function [coef, residual_rms] = linear_fit(x, y)
%LINEAR_FIT Least-squares straight line y = coef(1)*x + coef(2).
%   Solves the 2x2 normal equations with A\b and reports the RMS residual.
arguments
    x (16,1) double {mustBeFinite}
    y (16,1) double {mustBeFinite}
end
X = [x ones(16, 1)];
A = X' * X;
b = X' * y;
coef = A \ b;
r = y - X * coef;
residual_rms = sqrt(mean(r .^ 2));
end
