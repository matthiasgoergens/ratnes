; A test that runs where no program should may never come back. The Reset button then counts it as wrong and goes on with
; the next one. A console can get another place between its clocks by that, so on a console it is better to start again. This
; stands behind the tests' own code, so that it doesn't count for the runner's checksum.
again:  sei
        cld
        ldx #$FF
        txs
        lda single
        bmi ag1
        lda state
        cmp #$48
        bne ag1
        lda state+1
        cmp #$57
        bne ag1
        lda state+2
        cmp #$54
        bne ag1
        lda state+3
        cmp #1
        bne ag1
        lda target+1    ; 0 before the first test
        beq ag1
        lda #0
        sta $2000
        sta $2001
        sta $4010
        sta $4015
        sta mask
        inc stuck
        lda #<ignore
        sta nmi_to
        sta irq_to
        lda #>ignore
        sta nmi_to+1
        sta irq_to+1
        jsr blank       ; the PPU doesn't listen yet, for about a frame
        jsr blank
        jmp judged
ag1:    jmp reset
