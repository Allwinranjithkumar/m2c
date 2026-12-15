function [y, u] = pid_step_response(Kp, Ki, Kd)
%PID_STEP_RESPONSE Discrete PID controller driving a first-order plant.
%   Unit step set point, sample time 10 ms, plant gain 2 and time constant
%   0.25 s, actuator limited to +/-5 with conditional-integration anti-windup.
%   Returns the plant output y and the controller output u for 200 samples.
arguments
    Kp (1,1) double {mustBeNonnegative, mustBeFinite}
    Ki (1,1) double {mustBeNonnegative, mustBeFinite}
    Kd (1,1) double {mustBeNonnegative, mustBeFinite}
end
Ts = 0.01;
tau = 0.25;
Kplant = 2;
N = 200;
umax = 5;
y = zeros(1, N);
u = zeros(1, N);
integ = 0;
prev_err = 0;
x = 0;
a = exp(-Ts / tau);
for k = 1:N
    err = 1 - x;
    integ = integ + Ki * err * Ts;
    deriv = Kd * (err - prev_err) / Ts;
    v = Kp * err + integ + deriv;
    uk = min(max(v, -umax), umax);
    if uk ~= v
        % actuator saturated: undo this integration step (anti-windup)
        integ = integ - Ki * err * Ts;
    end
    x = a * x + Kplant * (1 - a) * uk;
    y(k) = x;
    u(k) = uk;
    prev_err = err;
end
end
