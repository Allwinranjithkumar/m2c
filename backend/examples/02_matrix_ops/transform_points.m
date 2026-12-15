function [Q, centroid, spread] = transform_points(P, theta, t)
%TRANSFORM_POINTS Rotate a set of 2-D points by theta and translate by t.
%   Q        - transformed points (2x8)
%   centroid - mean of the transformed points (2x1)
%   spread   - distance of each point from the centroid (1x8)
arguments
    P (2,8) double
    theta (1,1) double {mustBeFinite}
    t (2,1) double
end
R = [cos(theta) -sin(theta); sin(theta) cos(theta)];
Q = R * P;
for k = 1:size(Q, 2)
    Q(:, k) = Q(:, k) + t;
end
centroid = mean(Q, 2);
d = Q - repmat(centroid, 1, size(Q, 2));
spread = sqrt(sum(d .^ 2, 1));
end
