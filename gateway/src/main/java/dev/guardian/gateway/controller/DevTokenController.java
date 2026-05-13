package dev.guardian.gateway.controller;

import dev.guardian.gateway.security.JwtTokenProvider;
import org.springframework.context.annotation.Profile;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import reactor.core.publisher.Mono;

import java.util.Map;
import java.util.Set;

@RestController
@RequestMapping("/dev")
@Profile("dev")
public class DevTokenController {

    private static final Set<String> VALID_ROLES = Set.of("ADMIN", "OPERATOR", "VIEWER");

    private final JwtTokenProvider jwtTokenProvider;

    public DevTokenController(JwtTokenProvider jwtTokenProvider) {
        this.jwtTokenProvider = jwtTokenProvider;
    }

    @GetMapping("/token")
    public Mono<Map<String, String>> generateToken(
            @RequestParam String role,
            @RequestParam(defaultValue = "tenant-1") String tenantId) {

        String normalizedRole = role.toUpperCase();
        if (!VALID_ROLES.contains(normalizedRole)) {
            return Mono.error(new IllegalArgumentException(
                    "Invalid role. Valid: " + VALID_ROLES));
        }

        String token = jwtTokenProvider.generateToken(
                "dev-" + role.toLowerCase(), normalizedRole, tenantId
        );

        return Mono.just(Map.of(
                "token", token,
                "role", normalizedRole,
                "tenantId", tenantId,
                "usage", "Authorization: Bearer " + token
        ));
    }
}
