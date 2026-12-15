function [r1, r2, nroots] = quadratic_roots(a, b, c)
%QUADRATIC_ROOTS Real roots of a*x^2 + b*x + c = 0.
%   Roots that do not exist are returned as NaN; nroots is 0, 1 or 2.
%   Uses the cancellation-free form of the quadratic formula.
arguments
    a (1,1) double
    b (1,1) double
    c (1,1) double
end
r1 = NaN;
r2 = NaN;
nroots = 0;
if a == 0
    % degenerate case: linear equation b*x + c = 0
    if b ~= 0
        r1 = -c / b;
        nroots = 1;
    end
    return;
end
d = discriminant(a, b, c);
if d > 0
    s = 1;
    if b < 0
        s = -1;
    end
    q = -0.5 * (b + s * sqrt(d));
    r1 = q / a;
    r2 = c / q;
    nroots = 2;
elseif d == 0
    r1 = -b / (2 * a);
    r2 = r1;
    nroots = 1;
end
end

function d = discriminant(a, b, c)
d = b^2 - 4 * a * c;
end
