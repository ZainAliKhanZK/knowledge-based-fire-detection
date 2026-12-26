% =============================================================================
% Fire Guard AI - Camera-Only Knowledge Base (SWI-Prolog)
% Knowledge Representation and Reasoning (KRR) - AIM 503
% =============================================================================

:- dynamic fire/1.
:- dynamic smoke/0.
:- dynamic person_near/0.
:- dynamic no_person_long/0.
:- dynamic growing/0.
:- dynamic flickering/0.
:- dynamic voted_fire_box/1.

% --- Zone Ontology (O1, O2) ---
zone(stove_zone).
zone(unexpected_zone).

zone_class(stove_zone, expected_flame).
zone_class(Z, unexpected_flame) :- zone(Z), Z \= stove_zone.

% --- Evidence Rule (E1): camera temporal voting + flicker check ---
confirmed_fire(Z) :- voted_fire_box(Z), flickering.

% --- Core Rule 1: Normal (N1) ---
% "If the fire is on the stove, a person is near, and the fire is not growing,
%  then the situation is Normal."
rule_level(normal, 'N1') :-
    fire(stove_zone),
    person_near,
    \+ growing.

% Grace period (N2): person only recently stepped away
rule_level(normal, 'N2') :-
    fire(stove_zone),
    \+ person_near,
    \+ no_person_long,
    \+ growing.

% Default Exception (W1): unattended stove flame -> Warning
rule_level(warning, 'W1') :-
    fire(stove_zone),
    no_person_long,
    \+ growing.

% --- Core Rule 2: Danger (D1) ---
% "If there is a fire in any place where fire should not be, then it is Danger."
rule_level(danger, 'D1') :-
    fire(Z),
    zone_class(Z, unexpected_flame).

% Default Exception (D2): growing stove flame -> Danger
rule_level(danger, 'D2') :-
    fire(stove_zone),
    growing.

% --- Core Rule 3: Critical (K1) ---
% "If there is a fire in any place where fire should not be, and the camera
%  sees smoke then it is Critical."
rule_level(critical, 'K1') :-
    fire(Z),
    zone_class(Z, unexpected_flame),
    smoke.

% --- Conflict Resolution (H1): highest level wins ---
severity(normal, 1).
severity(warning, 2).
severity(danger, 3).
severity(critical, 4).

level(Best) :-
    rule_level(Best, _),
    severity(Best, S1),
    \+ (rule_level(Other, _), severity(Other, S2), S2 > S1).

% --- Non-Monotonic Reasoning Examples ---
% ?- assert(fire(stove_zone)), assert(person_near).
% ?- level(L).            % L = normal   (Rule 1: N1)
%
% ?- retract(person_near), assert(no_person_long).
% ?- level(L).            % L = warning  (W1 overrides default)
%
% ?- retract(no_person_long), assert(person_near).
% ?- level(L).            % L = normal   (W1 withdrawn!)
%
% ?- retractall(fire(_)), assert(fire(unexpected_zone)).
% ?- level(L).            % L = danger   (Rule 2: D1)
%
% ?- assert(smoke).
% ?- level(L).            % L = critical (Rule 3: K1)
