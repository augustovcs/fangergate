package bank;

import static org.junit.jupiter.api.Assertions.*;

import org.junit.jupiter.api.Test;

class AccountTest {
    @Test
    void depositIncreasesBalance() {
        Account account = new Account();
        account.deposit(500);
        assertEquals(500, account.balance());
    }
}
