////////////////////////////////////////////////////////////
//     pwrseq_vec_dim.c                                   //
//                                                        //
//     Supermicro Computer Confidential                   //
//                                                        //
//     Copyright (c) 2026 by Supermicro Computer          //
//     All rights reserved                                //
//                                                        //
////////////////////////////////////////////////////////////
#ifndef PWRSEQ_VEC_DIM_C
#define PWRSEQ_VEC_DIM_C

////////////////////////////////////////////////////////////
// Include File                                           //
////////////////////////////////////////////////////////////
#include "_user.h"

////////////////////////////////////////////////////////////
// Parameter Define                                       //
////////////////////////////////////////////////////////////
#define NR_MAX 2
#define NC_MAX 2
#define NR     2
#define NC     2

// Lower a dimension above (1..*_MAX); arrays stay at the exported size.
// Pin reads beyond the current size return 0: check [r+1] references and active-low signals.
#if NR < 1 || NR > NR_MAX
#error "NR must be 1..NR_MAX"
#endif
#if NC < 1 || NC > NC_MAX
#error "NC must be 1..NC_MAX"
#endif

////////////////////////////////////////////////////////////
// Global Veriables Declare                               //
////////////////////////////////////////////////////////////
typedef struct
{
    pwrcell_t bus[NR_MAX][NC_MAX];
    pwrcell_t out[NR_MAX][NC_MAX];
    struct
    {
        UINT8 t_1us:1;
    }time_isr;
    struct
    {
        UINT8 t_1us:1;
    }time;
}_pwrseq_vec_dim_var;

_pwrseq_vec_dim_var pwrseq_vec_dim_var = {
    .bus[0][0] = { .hi = {.cycle = 8}, .lo = {.cycle = 4}, .force = {.polar = 0} },
    .bus[0][1] = { .hi = {.cycle = 8}, .lo = {.cycle = 4}, .force = {.polar = 0} },
    .bus[1][0] = { .hi = {.cycle = 8}, .lo = {.cycle = 4}, .force = {.polar = 0} },
    .bus[1][1] = { .hi = {.cycle = 8}, .lo = {.cycle = 4}, .force = {.polar = 0} },
    .out[0][0] = { .hi = {.cycle = 8}, .lo = {.cycle = 4}, .force = {.polar = 0} },
    .out[0][1] = { .hi = {.cycle = 8}, .lo = {.cycle = 4}, .force = {.polar = 0} },
    .out[1][0] = { .hi = {.cycle = 8}, .lo = {.cycle = 4}, .force = {.polar = 0} },
    .out[1][1] = { .hi = {.cycle = 8}, .lo = {.cycle = 4}, .force = {.polar = 0} }
};

////////////////////////////////////////////////////////////
// pwrseq_vec_dim_Init()                                  //
//                                                        //
// Description: Variable Initialization                   //
//                                                        //
// Input:     None                                        //
//                                                        //
// Return:    None                                        //
////////////////////////////////////////////////////////////
void pwrseq_vec_dim_Init(void)
{
    for (UINT8 r = 0; r < NR; r++)
        for (UINT8 c = 0; c < NC; c++)
            pwrcell_Init(&pwrseq_vec_dim_var.bus[r][c]);
    for (UINT8 r = 0; r < NR; r++)
        for (UINT8 c = 0; c < NC; c++)
            pwrcell_Init(&pwrseq_vec_dim_var.out[r][c]);

    pwrseq_vec_dim_var.time_isr.t_1us = 0;
    pwrseq_vec_dim_var.time.t_1us     = 0;
}

void pwrseq_vec_dim_timer_1us_ISR(void)
{
    pwrseq_vec_dim_var.time_isr.t_1us = 1;
}

////////////////////////////////////////////////////////////
// GPIO Reference Table                                   //
////////////////////////////////////////////////////////////
typedef struct { GPIO_T* port; UINT32 pin; } pwrseq_gpio_ref_t;
static const pwrseq_gpio_ref_t bus_gpio[NR_MAX][NC_MAX] = {
    { { BUS_0_PORT, BUS_0_BIT }, { BUS_1_PORT, BUS_1_BIT } },
    { { BUS_2_PORT, BUS_2_BIT }, { BUS_3_PORT, BUS_3_BIT } }
};
static const pwrseq_gpio_ref_t out_gpio[NR_MAX][NC_MAX] = {
    { { OUT_0_PORT, OUT_0_BIT }, { OUT_1_PORT, OUT_1_BIT } },
    { { OUT_2_PORT, OUT_2_BIT }, { OUT_3_PORT, OUT_3_BIT } }
};

////////////////////////////////////////////////////////////
// Take Reduction Helpers                                 //
////////////////////////////////////////////////////////////
static UINT8 pwrseq_or_bus_level(UINT8 row_start, UINT8 row_n, UINT8 col_start, UINT8 col_n)
{
    UINT8 r, c;

    for (r = row_start; r < row_start + row_n && r < NR; r++)
    {
        for (c = col_start; c < col_start + col_n && c < NC; c++)
        {
            if (oemgpio_DI_Get(bus_gpio[r][c].port, bus_gpio[r][c].pin)) return 1;
        }
    }
    return 0;
}

void pwrseq_vec_dim_mainLoop(void)
{
UINT32 IRQ = m_oemsys_getIrq();

    if (pwrseq_vec_dim_var.time_isr.t_1us)
    {
        m_oemsys_IrqDis();
        pwrseq_vec_dim_var.time_isr.t_1us = 0;
        m_oemsys_setIrq(IRQ);
        pwrseq_vec_dim_var.time.t_1us = 1;
    }

    // Power cell handlers begin ////////////////////////////////////////////////////
    for (UINT8 r = 0; r < NR; r++)
    {
        for (UINT8 c = 0; c < NC; c++)
        {
            if (r == 0)
            {
                pwrseq_vec_dim_var.bus[r][c].hi.condition    = (1);
                pwrseq_vec_dim_var.bus[r][c].lo.condition    = 0;
                pwrseq_vec_dim_var.bus[r][c].force.condition = 0;
            }
            else
            {
                pwrseq_vec_dim_var.bus[r][c].hi.condition    = (0);
                pwrseq_vec_dim_var.bus[r][c].lo.condition    = 0;
                pwrseq_vec_dim_var.bus[r][c].force.condition = 0;
            }
        }
    }

    for (UINT8 r = 0; r < NR; r++)
    {
        for (UINT8 c = 0; c < NC; c++)
        {
            if (r == 0)
            {
                pwrseq_vec_dim_var.out[r][c].hi.condition    = (1);
                pwrseq_vec_dim_var.out[r][c].lo.condition    = 0;
                pwrseq_vec_dim_var.out[r][c].force.condition = 0;
            }
            else
            {
                pwrseq_vec_dim_var.out[r][c].hi.condition    = (pwrseq_or_bus_level(0, 1, 0, NC));
                pwrseq_vec_dim_var.out[r][c].lo.condition    = 0;
                pwrseq_vec_dim_var.out[r][c].force.condition = 0;
            }
        }
    }

    for (UINT8 r = 0; r < NR; r++)
        for (UINT8 c = 0; c < NC; c++)
            pwrcell_handle(&pwrseq_vec_dim_var.bus[r][c], pwrseq_vec_dim_var.time.t_1us, pwrseq_vec_dim_var.time.t_1us, bus_gpio[r][c].port, bus_gpio[r][c].pin);
    for (UINT8 r = 0; r < NR; r++)
        for (UINT8 c = 0; c < NC; c++)
            pwrcell_handle(&pwrseq_vec_dim_var.out[r][c], pwrseq_vec_dim_var.time.t_1us, pwrseq_vec_dim_var.time.t_1us, out_gpio[r][c].port, out_gpio[r][c].pin);
    // Power cell handlers end //////////////////////////////////////////////////////

    pwrseq_vec_dim_var.time.t_1us = 0;
}
#endif  //PWRSEQ_VEC_DIM_C
